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
"""

import errno
import fcntl
import os
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Final

DEFAULT_TIMEOUT: Final = 600.0
"""Seconds a backup waits for running commits to finish before it gives up."""
_POLL: Final = 0.05


class BarrierTimeoutError(RuntimeError):
    """The exclusive barrier could not be taken in time (a long commit is running)."""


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


__all__ = [
    "DEFAULT_TIMEOUT",
    "BarrierTimeoutError",
    "exclusive",
    "publishing",
]
