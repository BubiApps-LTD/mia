# SPDX-License-Identifier: AGPL-3.0-only

"""The ``raw`` layer and ``mia rebuild-warehouse`` (U-04): DuckDB views over the published lake files.

``attach_lake`` creates one view ``raw.<source>__<stream>`` per stream over the Parquet files of its
publishable pulls: complete pulls only (truncated pagination is never published, V-02); an ``unchanged``
pull wrote no file and its rows are those of the ``same_as`` pull (V-08), so every file is read once. A
stream whose pulls are all empty has no view yet, and the models that read it wait.

``rebuild_warehouse`` builds ``mia.duckdb`` from the lake from scratch into a temporary file and renames
it over the old one, so a failed rebuild leaves the previous warehouse in place. Given the project model, it
first publishes ``core.projects``/``core.connections``/``core.project_bindings`` (P1.08), from which models
derive ``project_id``. It refuses while another
process (the writer) holds the warehouse open (T-01). Given a catalog, it publishes ``meta.datasets`` and
``meta.columns`` after the models and fails (keeping the old file) on an undocumented table or column.
"""

import os
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

import duckdb

from mia.lake import LakeWriter
from mia.lake.replacement import data_pull_id, publishable
from mia.state.projects import ProjectSnapshot
from mia.warehouse.builder import RunReport, WarehouseBuilder, quote_identifier
from mia.warehouse.catalog import Catalog, publish_catalog
from mia.warehouse.graph import ModelGraph
from mia.warehouse.projects import publish_projects


class WarehouseBusyError(RuntimeError):
    """Another process holds ``mia.duckdb`` open."""


def _literal(text: str) -> str:
    return "'" + text.replace("'", "''") + "'"


def attach_lake(conn: duckdb.DuckDBPyConnection, lake: Path) -> tuple[str, ...]:
    """(Re)create the ``raw`` views over the lake; returns their qualified names."""
    records = LakeWriter(lake).pulls()
    by_id = {r.pull_id: r for r in records}
    files: dict[str, set[Path]] = defaultdict(set)
    for record in publishable(records):
        holder = by_id.get(data_pull_id(record))
        if holder is not None:
            files[f"{record.source}__{record.stream}"].update(f.absolute(lake) for f in holder.files)
    conn.execute("CREATE SCHEMA IF NOT EXISTS raw")
    names = []
    for view in sorted(files):
        paths = sorted(files[view])
        if not paths:
            continue
        listed = ", ".join(_literal(str(p)) for p in paths)
        conn.execute(
            f"CREATE OR REPLACE VIEW raw.{quote_identifier(view)} AS SELECT * FROM read_parquet([{listed}],"  # noqa: S608
            " union_by_name = true, hive_partitioning = false)"
        )
        names.append(f"raw.{view}")
    return tuple(names)


@dataclass(frozen=True)
class RebuildResult:
    path: Path
    raw_views: tuple[str, ...]
    report: RunReport


def rebuild_warehouse(
    lake: Path,
    target: Path,
    graph: ModelGraph,
    catalog: Catalog | None = None,
    projects: ProjectSnapshot | None = None,
) -> RebuildResult:
    """Build ``target`` from the lake from scratch; the old file is replaced only on success.

    ``projects`` (the project model of ``state.sqlite``) is published before the models run, so every
    ``project_id`` is derived from the current bindings (U-09).
    """
    if target.exists():
        try:
            duckdb.connect(str(target)).close()
        except duckdb.IOException as exc:
            if "lock" in str(exc).lower():
                raise WarehouseBusyError(
                    f"{target} is open in another process; stop the writer first"
                ) from exc
            # an unreadable or corrupt file is exactly what a rebuild replaces
    tmp = target.with_name(f".{target.name}.rebuild.tmp")
    for leftover in (tmp, tmp.with_name(tmp.name + ".wal")):
        leftover.unlink(missing_ok=True)
    try:
        with duckdb.connect(str(tmp)) as conn:
            views = attach_lake(conn, lake)
            if projects is not None:
                publish_projects(conn, projects)
            report = WarehouseBuilder(graph).build(conn)
            if catalog is not None:
                publish_catalog(conn, catalog)
            conn.execute("CHECKPOINT")
        os.replace(tmp, target)
        target.with_name(target.name + ".wal").unlink(missing_ok=True)
    finally:
        for leftover in (tmp, tmp.with_name(tmp.name + ".wal")):
            leftover.unlink(missing_ok=True)
    return RebuildResult(target, views, report)
