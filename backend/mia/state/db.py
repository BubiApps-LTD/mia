# SPDX-License-Identifier: AGPL-3.0-only

"""Opening ``state.sqlite``: file mode, WAL, foreign keys and transactional DDL."""

import os
import sqlite3
from pathlib import Path
from typing import Any, Final

from sqlalchemy import Engine, create_engine, event

DATA_DIR_ENV: Final = "MIA_DATA_DIR"
DEFAULT_DATA_DIR: Final = Path("/data")
STATE_FILE: Final = "state.sqlite"
BUSY_TIMEOUT_MS: Final = 5000


def data_dir() -> Path:
    """The data folder: ``$MIA_DATA_DIR`` or ``/data`` (U-06: one container, one data folder)."""
    configured = os.environ.get(DATA_DIR_ENV)
    return Path(configured) if configured else DEFAULT_DATA_DIR


def state_path(folder: Path | None = None) -> Path:
    return (folder if folder is not None else data_dir()) / STATE_FILE


IMMEDIATE: Final = "mia_immediate"
"""Execution option: the transaction starts with ``BEGIN IMMEDIATE`` (see ``immediate``)."""


def take_transaction_control(engine: Engine) -> None:
    """Let SQLAlchemy emit ``BEGIN`` itself so that DDL runs inside the transaction (pysqlite recipe).

    The sqlite3 module otherwise commits implicitly around DDL, and a failed migration would leave a
    half-applied schema behind. A connection with the ``IMMEDIATE`` option begins ``BEGIN IMMEDIATE``.
    """

    @event.listens_for(engine, "connect")
    def _connect(dbapi_connection: sqlite3.Connection, _record: Any) -> None:
        dbapi_connection.isolation_level = None

    @event.listens_for(engine, "begin")
    def _begin(conn: Any) -> None:
        conn.exec_driver_sql("BEGIN IMMEDIATE" if conn.get_execution_options().get(IMMEDIATE) else "BEGIN")


def immediate(engine: Engine) -> Engine:
    """``engine`` whose transactions take the write lock when they begin (``BEGIN IMMEDIATE``).

    For a transaction that reads a row and then writes depending on it (P17 review r2, P17F-r1-P17-05): a
    deferred one reads from a WAL snapshot and, when another connection committed meanwhile, its first
    write fails with ``SQLITE_BUSY_SNAPSHOT`` (no busy wait helps); an immediate one waits (``busy_timeout``)
    for the other writer and then reads what it committed."""
    return engine.execution_options(**{IMMEDIATE: True})


def _create_private_file(path: Path) -> None:
    """The file holds encrypted credentials: create it ``0600`` before SQLite does with the umask."""
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    except FileExistsError:
        return
    os.close(fd)


def create_state_engine(path: Path) -> Engine:
    """An engine on ``path`` in WAL mode with foreign keys on; the schema is not touched."""
    _create_private_file(path)
    engine = create_engine(f"sqlite:///{path}")
    take_transaction_control(engine)

    @event.listens_for(engine, "connect")
    def _pragmas(dbapi_connection: sqlite3.Connection, _record: Any) -> None:
        dbapi_connection.execute("PRAGMA journal_mode = WAL")
        dbapi_connection.execute("PRAGMA synchronous = NORMAL")
        dbapi_connection.execute("PRAGMA foreign_keys = ON")
        dbapi_connection.execute(f"PRAGMA busy_timeout = {BUSY_TIMEOUT_MS}")

    return engine
