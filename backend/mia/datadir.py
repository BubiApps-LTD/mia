# SPDX-License-Identifier: AGPL-3.0-only

"""The data folder layout (U-06: one container, one data folder) and ``mia init``.

``init_data_dir`` is idempotent: it creates the missing folders of the layout in
docs/architecture/overview.md (mode ``0700``), loads the master key or generates it on first start (S-01)
and creates or upgrades ``state.sqlite`` to the head revision (T-05). Existing files are never touched.
"""

from dataclasses import dataclass
from pathlib import Path
from typing import Final

from mia.state import head_revision, open_state, state_path
from mia.vault import LoadedMasterKey, load_master_key

LAYOUT: Final = ("lake", "published", "tmp", "repos", "exports", "backups", "logs")
WAREHOUSE_FILE: Final = "mia.duckdb"
FOLDER_MODE: Final = 0o700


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
    engine = open_state(state_path(folder))
    engine.dispose()
    return InitResult(folder, tuple(created), master, head_revision())
