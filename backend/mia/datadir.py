# SPDX-License-Identifier: AGPL-3.0-only

"""The data folder layout (U-06: one container, one data folder) and ``mia init``.

``ensure_layout`` creates the layout folders; the service start calls it too (P14.29).
``init_data_dir`` is idempotent: it creates the missing folders of the layout in
docs/architecture/overview.md (mode ``0700``), loads the master key or generates it on first start (S-01)
and creates or upgrades ``state.sqlite`` to the head revision (T-05) through the upgrade path
(``mia.upgrade``: version check, pre-upgrade backup, migrations, P10.06). Existing files are never touched.
"""

import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from mia.lake.barrier import SERVICE_LOCK, offline, serving
from mia.lake.barrier import ServiceRunningError as ServiceRunningError
from mia.state import head_revision, open_state, state_path
from mia.state.setup import mark_master_key_generated
from mia.vault import LoadedMasterKey, load_master_key

log = logging.getLogger(__name__)

LAYOUT: Final = ("lake", "published", "tmp", "repos", "exports", "backups", "logs")
WAREHOUSE_FILE: Final = "mia.duckdb"
FOLDER_MODE: Final = 0o700
SERVICE_LOCK_FILE: Final = SERVICE_LOCK
"""The running service holds an advisory ``flock`` on this empty file, shared, for its whole life
(``service_lock``); ``mia restore`` and ``mia purge`` take it exclusive (``service_stopped``) and are refused
while the service runs (P10 review rx, P7 review rx). One implementation: ``mia.lake.barrier``."""
service_lock = serving
service_stopped = offline


@dataclass(frozen=True)
class InitResult:
    data_dir: Path
    created: tuple[str, ...]
    """Layout folders that did not exist before this run."""
    master_key: LoadedMasterKey
    state_revision: str


def ensure_layout(folder: Path) -> tuple[str, ...]:
    """Create the data folder and every missing ``LAYOUT`` folder with mode ``0700``; idempotent.

    Returns the layout folders this call created. ``mia init`` and the service start both call it (P14.29: a
    compose install never runs ``mia init``); existing folders and their contents are never touched.
    """
    folder.mkdir(mode=FOLDER_MODE, parents=True, exist_ok=True)
    created = []
    for name in LAYOUT:
        path = folder / name
        if not path.exists():
            path.mkdir(mode=FOLDER_MODE)
            created.append(name)
    return tuple(created)


def init_data_dir(folder: Path, key_path: Path) -> InitResult:
    created = ensure_layout(folder)
    master = load_master_key(key_path, state_file=state_path(folder))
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
    return InitResult(folder, created, master, head_revision())
