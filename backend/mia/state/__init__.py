# SPDX-License-Identifier: AGPL-3.0-only

"""Application state in ``<data dir>/state.sqlite`` (SQLite in WAL mode, SQLAlchemy Core, Alembic).

Holds settings, the credential vault records and the scheduler queue; later tasks add the generation pointer,
proposals and the audit log as new forward-only revisions under ``backend/migrations/versions`` (T-05).
The state database is never attached to DuckDB or reachable from agent SQL (S-02).
"""

from mia.state.db import (
    DATA_DIR_ENV,
    DEFAULT_DATA_DIR,
    STATE_FILE,
    create_state_engine,
    data_dir,
    state_path,
)
from mia.state.migrations import (
    MigrationError,
    current_revision,
    head_revision,
    open_state,
    upgrade,
    upgrade_engine,
)
from mia.state.records import SqliteRecordStore

__all__ = [
    "DATA_DIR_ENV",
    "DEFAULT_DATA_DIR",
    "STATE_FILE",
    "MigrationError",
    "SqliteRecordStore",
    "create_state_engine",
    "current_revision",
    "data_dir",
    "head_revision",
    "open_state",
    "state_path",
    "upgrade",
    "upgrade_engine",
]
