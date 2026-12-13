# SPDX-License-Identifier: AGPL-3.0-only

"""The writer barrier of a data folder (P10.05): a backup snapshot sees one consistent generation boundary.

Everything that changes what a backup copies takes the barrier **shared** around its commit step: a lake
pull, compaction, retention or erasure record and the file deletions that follow it, a sweep, and a
published generation (rename, pointer switch, prune). A backup takes it **exclusive** for its short
snapshot step only: the online ``state.sqlite`` backup, a hard link of the current generation file and of
every lake file the manifest lists, and the manifest records themselves. While the barrier is held no new
pull or generation is published and no lake file is deleted; after it the hard links pin the files, so
the slow copy runs while the writer goes on.

The barrier is an advisory ``flock`` on the data folder itself (its directory descriptor; no lock file is
created), so it holds across processes (the service and a ``mia backup`` run by ``docker exec``) and across
threads of one process (each holder opens its own file description). Shared holders never wait for each
other.

**Service lock** (P7 review rx). The running service holds ``<data dir>/service.lock`` shared for its whole
life (``serving``); a command that needs the service stopped (``mia purge``, ``mia restore``, which erases
the suppressed people again) holds it exclusive (``offline``) and refuses at once while a service runs.
The service's memory holds data no file operation reaches (MCP result pages behind ``sql_page``, the
panel's log buffer), so an erasure must not run beside it. A service that starts while such a command runs
waits for it. A separate lock file, not the barrier: a backup runs beside the service.

**Warehouse build lock** (P17 review r1, T-01). Every rebuild of ``mia.duckdb`` and the publish that copies it
(the service's publisher, its demo load and erasures, ``mia rebuild-warehouse`` by ``docker exec``, a
restore) holds ``<data dir>/warehouse.lock`` exclusive (``building``), so only one process writes the file at
a time; a second build waits for the first instead of failing on DuckDB's file lock. Re-entrant in one
thread.
"""

import errno
import fcntl
import logging
import os
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Final

DEFAULT_TIMEOUT: Final = 600.0
"""Seconds a backup waits for running commits to finish before it gives up."""
SERVICE_LOCK: Final = "service.lock"
WAREHOUSE_LOCK: Final = "warehouse.lock"
_POLL: Final = 0.05
_offline_depth: dict[Path, int] = {}
_offline_guard = threading.Lock()
_building = threading.local()
log = logging.getLogger(__name__)


class BarrierTimeoutError(RuntimeError):
    """The exclusive barrier could not be taken in time (a long commit is running)."""


class ServiceRunningError(RuntimeError):
    """The MIA service (or another maintenance command) uses the data folder; nothing was changed."""


def _open(data_dir: Path) -> int:
    data_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    return os.open(data_dir, os.O_RDONLY | os.O_DIRECTORY)


@contextmanager
def publishing(data_dir: Path) -> Iterator[None]:
    """Hold the barrier shared around a commit (waits while a backup snapshot runs)."""
    fd = _open(data_dir)
    try:
        fcntl.flock(fd, fcntl.LOCK_SH)
        yield
    finally:
        os.close(fd)  # closing the descriptor releases the lock


@contextmanager
def exclusive(data_dir: Path, *, timeout: float = DEFAULT_TIMEOUT) -> Iterator[None]:
    """Hold the barrier exclusive: no commit runs until the block ends."""
    fd = _open(data_dir)
    try:
        deadline = time.monotonic() + timeout
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError as exc:
                if exc.errno not in (errno.EWOULDBLOCK, errno.EAGAIN):
                    raise
                if time.monotonic() >= deadline:
                    raise BarrierTimeoutError(
                        f"the writer barrier stayed busy for {timeout:g} s; try again later"
                    ) from None
                time.sleep(_POLL)
        yield
    finally:
        os.close(fd)


@contextmanager
def building(data_dir: Path) -> Iterator[None]:
    """Hold the warehouse build lock exclusive around a rebuild of ``mia.duckdb`` and its publish; waits
    while another process or thread builds. Re-entrant in one thread."""
    key = data_dir.resolve()
    held: dict[Path, int] = getattr(_building, "held", None) or {}
    _building.held = held
    if held.get(key, 0) > 0:
        held[key] += 1
        try:
            yield
        finally:
            held[key] -= 1
        return
    data_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd = os.open(data_dir / WAREHOUSE_LOCK, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        held[key] = 1
        try:
            yield
        finally:
            held.pop(key, None)
    finally:
        os.close(fd)  # closing the descriptor releases the lock


def _open_service_lock(data_dir: Path) -> int:
    data_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    return os.open(data_dir / SERVICE_LOCK, os.O_RDWR | os.O_CREAT, 0o600)


def _try_flock(fd: int, mode: int) -> bool:
    try:
        fcntl.flock(fd, mode | fcntl.LOCK_NB)
    except OSError as exc:
        if exc.errno not in (errno.EWOULDBLOCK, errno.EAGAIN):
            raise
        return False
    return True


@contextmanager
def serving(data_dir: Path) -> Iterator[None]:
    """Held shared by the running service; waits while ``mia purge`` or ``mia restore`` runs."""
    fd = _open_service_lock(data_dir)
    try:
        if not _try_flock(fd, fcntl.LOCK_SH):
            log.warning("a maintenance command (mia purge, mia restore) is running: the service waits for it")
            fcntl.flock(fd, fcntl.LOCK_SH)
        yield
    finally:
        os.close(fd)  # closing the descriptor releases the lock


@contextmanager
def offline(data_dir: Path) -> Iterator[None]:
    """Held exclusive by a command that needs the service stopped; ``ServiceRunningError`` at once while a
    service or another such command holds the data folder. Re-entrant in one process (a restore erases)."""
    key = data_dir.resolve()
    with _offline_guard:
        nested = _offline_depth.get(key, 0) > 0
        if nested:
            _offline_depth[key] += 1
    if nested:
        try:
            yield
        finally:
            with _offline_guard:
                _offline_depth[key] -= 1
        return
    fd = _open_service_lock(data_dir)
    try:
        if not _try_flock(fd, fcntl.LOCK_EX):
            raise ServiceRunningError(
                "the MIA service or another mia purge/restore is using this data folder: stop the MIA "
                "service first (its memory holds query results and log records that an erasure cannot reach)"
            )
        with _offline_guard:
            _offline_depth[key] = 1
        try:
            yield
        finally:
            with _offline_guard:
                _offline_depth.pop(key, None)
    finally:
        os.close(fd)


__all__ = [
    "DEFAULT_TIMEOUT",
    "SERVICE_LOCK",
    "WAREHOUSE_LOCK",
    "BarrierTimeoutError",
    "ServiceRunningError",
    "building",
    "exclusive",
    "offline",
    "publishing",
    "serving",
]
