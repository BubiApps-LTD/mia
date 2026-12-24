# SPDX-License-Identifier: AGPL-3.0-only

"""Forward-only Alembic migrations of ``state.sqlite`` (T-05).

Revisions live in ``backend/migrations/versions``; inside the image they ship in the wheel as
``mia/_migrations``. Every revision runs in its own transaction together with its ``alembic_version``
update, so an interrupted upgrade resumes at the first unapplied revision. There is no downgrade: a
revision's ``downgrade`` only raises, and a database newer than this code stops startup.
"""

import sqlite3
import threading
from pathlib import Path
from typing import Final

from alembic import command
from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import Connection, Engine, create_engine
from sqlalchemy.pool import StaticPool

from mia.state.db import create_state_engine, state_path, take_transaction_control

_PACKAGED: Final = Path(__file__).resolve().parents[1] / "_migrations"
_SOURCE: Final = Path(__file__).resolve().parents[2] / "migrations"
# Alembic's ``context`` is one module proxy per process, installed and deleted around each run: two upgrades
# overlapping in one process (a demo load's thread and the app's startup) broke each other with
# ``KeyError: 'config'``, so one process runs one upgrade at a time (P24 review r2)
_UPGRADE_LOCK: Final = threading.Lock()


class MigrationError(RuntimeError):
    """The state database cannot be brought to the head revision."""


def script_location() -> Path:
    for candidate in (_PACKAGED, _SOURCE):
        if (candidate / "env.py").is_file():
            return candidate
    raise MigrationError("the state migration scripts are missing from this installation")


def _config(connection: Connection | None = None) -> Config:
    config = Config()
    config.set_main_option("script_location", str(script_location()))
    if connection is not None:
        config.attributes["connection"] = connection
    return config


def head_revision() -> str:
    head = ScriptDirectory.from_config(_config()).get_current_head()
    if head is None:
        raise MigrationError("the state migration chain has no head revision")
    return head


def current_revision(engine: Engine) -> str | None:
    with engine.connect() as conn:
        return MigrationContext.configure(conn).get_current_revision()


def upgrade_engine(engine: Engine) -> None:
    """Apply every missing revision; a no-op at head. A revision unknown to this code is refused."""
    script = ScriptDirectory.from_config(_config())
    current = current_revision(engine)
    if current is not None and current not in {s.revision for s in script.walk_revisions()}:
        raise MigrationError(
            f"state.sqlite is at revision {current}, which this version does not know; "
            "migrations are forward-only, so run a MIA version at least as new as the one that wrote it"
        )
    with _UPGRADE_LOCK, engine.connect() as conn:
        command.upgrade(_config(conn), "head")


def upgrade(conn: sqlite3.Connection) -> None:
    """Upgrade an open sqlite3 connection to the head revision (the ``migrations:test`` entry point).

    The connection must not be inside a transaction; its ``isolation_level`` is restored afterwards.
    """
    if conn.in_transaction:
        raise MigrationError("upgrade needs a connection without an open transaction")
    saved = conn.isolation_level
    engine = create_engine("sqlite://", creator=lambda: conn, poolclass=StaticPool)
    take_transaction_control(engine)
    try:
        upgrade_engine(engine)
    finally:
        conn.isolation_level = saved


def open_state(path: Path | None = None) -> Engine:
    """Open ``state.sqlite`` (default ``<data dir>/state.sqlite``) and upgrade it to the head revision."""
    engine = create_state_engine(path if path is not None else state_path())
    try:
        upgrade_engine(engine)
    except BaseException:
        engine.dispose()
        raise
    return engine
