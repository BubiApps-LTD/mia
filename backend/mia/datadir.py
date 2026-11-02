# SPDX-License-Identifier: AGPL-3.0-only

"""The data folder layout (U-06: one container, one data folder) and ``mia init``.

``init_data_dir`` is idempotent: it creates the missing folders of the layout in
docs/architecture/overview.md (mode ``0700``), loads the master key or generates it on first start (S-01)
and creates or upgrades ``state.sqlite`` to the head revision (T-05) through the upgrade path
(``mia.upgrade``: version check, pre-upgrade backup, migrations, P10.06). Existing files are never touched.
"""

import fcntl
import logging
import os
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from mia.state import head_revision, open_state, state_path
from mia.state.setup import mark_master_key_generated
from mia.vault import LoadedMasterKey, load_master_key

log = logging.getLogger(__name__)

LAYOUT: Final = ("lake", "published", "tmp", "repos", "exports", "backups", "logs")
WAREHOUSE_FILE: Final = "mia.duckdb"
FOLDER_MODE: Final = 0o700
SERVICE_LOCK_FILE: Final = "service.lock"
"""The running service holds an advisory ``flock`` on this empty file, shared, for its whole life;
``mia restore`` takes it exclusive and is refused while the service runs (P10 review rx)."""


class ServiceRunningError(RuntimeError):
    """The MIA service holds the data folder's service lock."""


def _open_service_lock(folder: Path) -> int:
    folder.mkdir(mode=FOLDER_MODE, parents=True, exist_ok=True)
    return os.open(folder / SERVICE_LOCK_FILE, os.O_RDWR | os.O_CREAT, 0o600)  # not inherited (PEP 446)


@contextmanager
def service_lock(folder: Path) -> Iterator[None]:
    """Held shared by the running service from before its startup upgrade until it has stopped. Waits
    while a restore holds it exclusive, so the service never starts on a half-restored data folder."""
    fd = _open_service_lock(folder)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
        except BlockingIOError:
            log.warning("a mia restore is running on %s; the service starts when it has finished", folder)
            fcntl.flock(fd, fcntl.LOCK_SH)
        yield
    finally:
        os.close(fd)  # closing the descriptor releases the lock


@contextmanager
def service_stopped(folder: Path) -> Iterator[None]:
    """Hold the service lock exclusive (``mia restore``); ``ServiceRunningError`` while the service runs."""
    fd = _open_service_lock(folder)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ServiceRunningError(
                f"the MIA service is running on {folder}: stop the MIA service before a restore"
            ) from None
        yield
    finally:
        os.close(fd)


@dataclass(frozen=True)
class InitResult:
    data_dir: Path
    created: tuple[str, ...]
    """Layout folders that did not exist before this run."""
    master_key: LoadedMasterKey
    state_revision: str


def init_data_dir(folder: Path, key_path: Path) -> InitResult:
    folder.mkdir(mode=FOLDER_MODE, parents=True, exist_ok=True)
    created = []
    for name in LAYOUT:
        path = folder / name
        if not path.exists():
            path.mkdir(mode=FOLDER_MODE)
            created.append(name)
    master = load_master_key(key_path)
    # P10.06: the version check, the pre-upgrade backup and the migrations run here as at service startup.
    from mia.upgrade import prepare_startup

    prepare_startup(folder)
    engine = open_state(state_path(folder))
    try:
        if master.generated:
            # P2.03: the panel's setup wizard offers the generated key file for a one-time download.
            mark_master_key_generated(engine, master.key.key_id)
    finally:
        engine.dispose()
    return InitResult(folder, tuple(created), master, head_revision())
