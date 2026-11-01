# SPDX-License-Identifier: AGPL-3.0-only

"""Read-only integrity probe of ``mia.duckdb`` (T-01: it never writes; a writer lock is reported)."""

import enum
from dataclasses import dataclass
from pathlib import Path

import duckdb


class WarehouseState(enum.StrEnum):
    MISSING = "missing"
    LOCKED = "locked"
    """The writer process holds the file; it cannot be opened from another process."""
    OK = "ok"
    UNREADABLE = "unreadable"


@dataclass(frozen=True)
class Inspection:
    state: WarehouseState
    tables: int = 0
    error: str = ""
    """Exception type only, never the message (it may carry paths or data)."""


def inspect_warehouse(path: Path) -> Inspection:
    if not path.exists():
        return Inspection(WarehouseState.MISSING)
    try:
        with duckdb.connect(str(path), read_only=True) as conn:
            row = conn.execute("SELECT count(*) FROM duckdb_tables()").fetchone()
            conn.execute("PRAGMA database_size").fetchall()
    except duckdb.Error as exc:
        if isinstance(exc, duckdb.IOException) and "lock" in str(exc).lower():
            return Inspection(WarehouseState.LOCKED)
        return Inspection(WarehouseState.UNREADABLE, error=type(exc).__name__)
    return Inspection(WarehouseState.OK, tables=int(row[0]) if row else 0)


def missing_lake_files(path: Path, lake: Path) -> int | None:
    """How many files the ``raw`` views of ``path`` read that are not in ``lake``; None when unreadable.

    A generation restored into a data folder at another path, or onto a lake without some of its files,
    names files that are not there: such a generation must be rebuilt from the lake (P10.05).
    """
    from mia.warehouse.raw import referenced_lake_files

    try:
        with duckdb.connect(str(path), read_only=True) as conn:
            files = referenced_lake_files(conn)
    except duckdb.Error:
        return None
    root = lake.resolve()
    return sum(1 for f in files if not f.is_file() or not f.resolve().is_relative_to(root))
