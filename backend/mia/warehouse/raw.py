# SPDX-License-Identifier: AGPL-3.0-only

"""The ``raw`` layer and ``mia rebuild-warehouse`` (U-04): DuckDB views over the published lake files.

``attach_lake`` creates one view ``raw.<source>__<stream>`` per stream over the Parquet files of its
publishable pulls: complete pulls only (truncated pagination is never published, V-02); an ``unchanged``
pull wrote no file and its rows are those of the ``same_as`` pull (V-08), so every file is read once. The
files are the live ones of ``LakeIndex``: a compacted month is read from its one compaction file (P1.15). A
stream whose pulls are all empty has no view yet, and the models that read it wait, unless the stream is
**declared** (``declared``: view name → raw Arrow schema; ``declared_raw_schemas`` lists the connectors'
streams): then an empty stand-in view with the stream's columns and the provenance columns takes its place,
so a model that unions several optional streams (e.g. the RevenueCat export, REST and webhook paths) builds
from the streams a user has, not only once every stream has a pull (P4.04).

Every App Store Connect and Google Play view also has ``store_item_ref`` (P14.02): the store item its row
names, from the stream's declared app keys (``raw_app_keys``: raw columns or ``fields_json`` keys, first
non-empty wins; NULL when none names one). It is computed in the view, so raw files stay untouched (U-04,
V-01) and pulls written before a parse fix are covered too; project scope filters these views through
``link.store_item_app`` on it (``mia.mcp.sandbox.compiler``).

Rows alone do not say which pull replaced a scope, so ``attach_lake`` also writes ``raw.published_pulls``:
one row per publishable pull with its own ``pulled_at``, ``source_revision`` and window,
``data_pull_id``, the pull whose rows it has, and ``store_app_ref``, the one store app a per-app pull read
(``mia.warehouse.lakemeta.pull_app_ref``, P14.03). ``replace_scope`` models rank these pulls, not the rows: an
``empty`` pull still replaces the account days of its window (V-02), and an ``unchanged`` pull ranks with
its own revision and time while its rows are read from ``same_as`` (V-08).

The views name their files explicitly, so a warehouse and every published generation copied from it keep
reading the files they were built over. ``lake_files_in_use`` lists those files; a compaction's replaced
files are deleted only when no reader names them (``mia.lake.compaction.release_replaced``, P1.15).

``rebuild_warehouse`` builds ``mia.duckdb`` from the lake from scratch into a temporary file and renames
it over the old one, so a failed rebuild leaves the previous warehouse in place. Given the project model, it
first publishes ``core.projects``/``core.connections``/``core.project_bindings`` (P1.08), from which models
derive ``project_id``, ``core.mia_actions`` from the applied changes of the action log (P9.16),
``hist.live_entity_reads`` from the live reads of ``live_entity_get`` (P9.18), and
``meta.pulls``/``meta.retention_log`` from the lake records (P1.15). It refuses while another process (the
writer) holds the warehouse open (T-01). Given a catalog, it publishes
``meta.datasets`` and ``meta.columns`` after the models and fails (keeping the old file) on an undocumented
table or column. After the models it creates the ``core_as_of.<table>(ts)`` table macros over the ``hist``
versions (``mia.warehouse.asof``, P7.06), which every published generation copies.
"""

import os
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Final

import duckdb
import pyarrow as pa

from mia.datadir import WAREHOUSE_FILE
from mia.lake import LakeIndex
from mia.lake.replacement import data_pull_id, publishable
from mia.lake.writer import LakeWriter
from mia.state.action_log import AppliedChange
from mia.state.generations import PUBLISHED_DIR
from mia.state.live_reads import LiveReadField
from mia.state.projects import DeletedAccount, ProjectSnapshot
from mia.warehouse.actions import publish_actions
from mia.warehouse.asof import publish_as_of_macros
from mia.warehouse.builder import RunReport, WarehouseBuilder, quote_identifier
from mia.warehouse.capabilities import publish_capabilities
from mia.warehouse.catalog import Catalog, publish_catalog
from mia.warehouse.graph import ModelGraph
from mia.warehouse.lakemeta import default_pull_apps, publish_lake_meta, pull_app_ref, without_deleted
from mia.warehouse.live_reads import publish_live_reads
from mia.warehouse.projects import publish_projects
from mia.warehouse.raw_current import current_sql, current_view
from mia.warehouse.reportdefs import publish_agent_report_defs, publish_report_defs
from mia.warehouse.worker import BuildLimits, default_build_limits

if TYPE_CHECKING:  # connectors load lazily
    from mia.connectors.base.spec import ReplacementSpec

_PARQUET_LITERAL: Final = re.compile(r"'((?:[^']|'')*\.parquet)'")


class WarehouseBusyError(RuntimeError):
    """Another process holds ``mia.duckdb`` open."""


def _literal(text: str) -> str:
    return "'" + text.replace("'", "''") + "'"


PUBLISHED_PULLS: Final = "raw.published_pulls"
_PUBLISHED_PULLS_DDL: Final = f"""CREATE OR REPLACE TABLE {PUBLISHED_PULLS} (
    source VARCHAR NOT NULL, stream VARCHAR NOT NULL, account_id VARCHAR NOT NULL, pull_id VARCHAR NOT NULL,
    data_pull_id VARCHAR NOT NULL, pulled_at TIMESTAMPTZ NOT NULL, source_revision VARCHAR,
    window_start DATE, window_end DATE, store_app_ref VARCHAR)"""


def declared_raw_schemas() -> dict[str, pa.Schema]:
    """The raw schema of every stream a shipped connector declares (``<source>__<stream>`` → schema).

    The demo's synthetic RevenueCat lifecycle feed (``revenuecat__events``), store install day files
    (``<store>__installs_daily``) and ad network streams (``<network>__campaigns``,
    ``__campaign_country_daily``, ``__conversions_daily``; a connector's own declaration wins) are declared
    too, so the revenue, store and ad models build without them, and so are the configuration snapshot
    streams no connector pulls yet (``mia.warehouse.config_streams``, P7.05).
    """
    from mia.connectors.registry import raw_schemas  # connectors and the demo load lazily
    from mia.demo.generator import (
        ASC_SCHEMA,
        CAMPAIGNS_SCHEMA,
        CONVERSIONS_SCHEMA,
        EVENTS_SCHEMA,
        PERF_SCHEMA,
        PLAY_SCHEMA,
        REVENUE_SOURCE,
    )
    from mia.demo.identity import AD_NETWORKS
    from mia.warehouse.config_streams import PENDING_RAW_SCHEMAS

    return {
        # configuration snapshot streams no connector pulls yet (P7.05): the hist.* configuration models
        # build empty until a connector declares the stream itself (its declaration wins)
        **PENDING_RAW_SCHEMAS,
        # the demo's ad network streams, so the ad models build from the networks a user has connected
        **{f"{n}__campaigns": CAMPAIGNS_SCHEMA for n in AD_NETWORKS},
        **{f"{n}__campaign_country_daily": PERF_SCHEMA for n in AD_NETWORKS},
        **{f"{n}__conversions_daily": CONVERSIONS_SCHEMA for n in ("google_ads", "meta_ads")},
        **raw_schemas(),
        f"{REVENUE_SOURCE}__events": EVENTS_SCHEMA,
        "app_store_connect__installs_daily": ASC_SCHEMA,
        "google_play__installs_daily": PLAY_SCHEMA,
    }


def _duckdb_type(kind: pa.DataType) -> str:
    if pa.types.is_string(kind) or pa.types.is_large_string(kind):
        return "VARCHAR"
    if pa.types.is_timestamp(kind):
        return "TIMESTAMPTZ" if kind.tz else "TIMESTAMP"
    if pa.types.is_date(kind):
        return "DATE"
    if pa.types.is_decimal(kind):
        return f"DECIMAL({kind.precision}, {kind.scale})"
    if pa.types.is_boolean(kind):
        return "BOOLEAN"
    if pa.types.is_integer(kind):
        return "BIGINT"
    if pa.types.is_floating(kind):
        return "DOUBLE"
    # nested columns (the GA4 BigQuery export, P5.03): repeated fields and records
    if pa.types.is_list(kind) or pa.types.is_large_list(kind):
        return f"{_duckdb_type(kind.value_type)}[]"
    if pa.types.is_struct(kind):
        fields = ", ".join(f"{quote_identifier(f.name)} {_duckdb_type(f.type)}" for f in kind)
        return f"STRUCT({fields})"
    raise ValueError(f"no stand-in column type for {kind}")


def _empty_select(schema: pa.Schema) -> str:
    """A row-less SELECT with the columns a stream's lake files have (its own and the provenance columns)."""
    columns = ", ".join(
        f"CAST(NULL AS {_duckdb_type(f.type)}) AS {quote_identifier(f.name)}"
        for f in LakeWriter.output_schema(schema)
    )
    return f"SELECT {columns} WHERE false"


STORE_ITEM_COLUMN: Final = "store_item_ref"
_FIELDS_JSON: Final = "fields_json"


def _app_key_expr(keys: Sequence[str], columns: Sequence[str]) -> str:
    """``coalesce(...)`` of the declared app keys present in the view; ``fields_json`` keys otherwise."""
    parts = []
    for key in keys:
        if key in columns:
            value = f"CAST({quote_identifier(key)} AS VARCHAR)"
        elif _FIELDS_JSON in columns:
            value = f"json_extract_string({_FIELDS_JSON}, {_literal(f'$."{key}"')})"
        else:
            continue
        parts.append(f"nullif(trim({value}), '')")
    if not parts:
        return "CAST(NULL AS VARCHAR)"
    return parts[0] if len(parts) == 1 else f"coalesce({', '.join(parts)})"


def _create_view(conn: duckdb.DuckDBPyConnection, view: str, body: str, keys: Sequence[str] | None) -> None:
    """``raw.<view>`` over ``body``; with app ``keys`` also its ``store_item_ref`` column (P14.02)."""
    if keys is not None:
        columns = [str(r[0]) for r in conn.execute(f"DESCRIBE {body}").fetchall()]
        body = f"SELECT *, {_app_key_expr(keys, columns)} AS {STORE_ITEM_COLUMN} FROM ({body})"  # noqa: S608
    conn.execute(f"CREATE OR REPLACE VIEW raw.{quote_identifier(view)} AS {body}")


def _read_parquet(paths: Sequence[Path]) -> str:
    listed = ", ".join(_literal(str(p)) for p in paths)
    return f"SELECT * FROM read_parquet([{listed}], union_by_name = true, hive_partitioning = false)"  # noqa: S608


def attach_lake(
    conn: duckdb.DuckDBPyConnection,
    lake: Path,
    declared: Mapping[str, pa.Schema] | None = None,
    deleted: Sequence[DeletedAccount] = (),
    app_keys: Mapping[str, Sequence[str]] | None = None,
    replacements: "Mapping[str, ReplacementSpec] | None" = None,
) -> tuple[str, ...]:
    """(Re)create the ``raw`` views over the lake and ``raw.published_pulls``; returns the view names.

    A ``declared`` stream (default: ``declared_raw_schemas()``; ``{}`` for none) without lake files gets an
    empty stand-in view (not in the returned names). The pulls of a ``deleted`` project's lake accounts made
    up to its deletion are left out (KARAR review r1, KR9); their files stay (U-04) and are read only when a
    later pull's rows are theirs (``unchanged``, V-08). A compaction file that merged such a pull with a
    published one serves only the published pulls' rows (``pull_id``, KARAR review r2). A view named in
    ``app_keys`` (default: ``raw_app_keys()``) gets ``store_item_ref`` (P14.02). Every view with a declared
    replacement rule (``replacements``, default: ``raw_replacements()``) also gets its ``__current`` view
    (``mia.warehouse.raw_current``, P14.18; not in the returned names). The hundreds of views are created in
    one transaction, not committed (and synced to disk) one by one; the schema is committed first, so the
    WAL file that tells lake maintenance a rebuild is writing (``lake_files_in_use``) exists from the start.
    """
    conn.execute("CREATE SCHEMA IF NOT EXISTS raw")
    conn.execute("BEGIN TRANSACTION")
    try:
        names = _attach_lake(conn, lake, declared, deleted, app_keys, replacements)
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    conn.execute("COMMIT")
    return names


def _attach_lake(
    conn: duckdb.DuckDBPyConnection,
    lake: Path,
    declared: Mapping[str, pa.Schema] | None,
    deleted: Sequence[DeletedAccount],
    app_keys: Mapping[str, Sequence[str]] | None,
    replacements: "Mapping[str, ReplacementSpec] | None",
) -> tuple[str, ...]:
    if app_keys is None:
        from mia.connectors.registry import raw_app_keys  # connectors load lazily

        app_keys = raw_app_keys()
    if replacements is None:
        from mia.connectors.registry import raw_replacements

        replacements = raw_replacements()
    index = LakeIndex.read(lake)
    published = without_deleted(publishable(index.pulls), deleted)
    holders = {data_pull_id(r) for r in published}
    files: dict[str, set[Path]] = {
        f"{source}__{stream}": paths for (source, stream), paths in index.stream_files(holders).items()
    }
    # a compaction file that also holds pulls left out (a deleted account's earlier pull, KARAR review r2)
    # serves only the rows of the pulls that are published
    partial: dict[Path, tuple[str, ...]] = {
        c.file.absolute(lake): tuple(sorted(holders & set(c.pull_ids)))
        for c in index.live_compactions()
        if holders & set(c.pull_ids) and not set(c.pull_ids) <= holders
    }
    conn.execute(_PUBLISHED_PULLS_DDL)
    apps = default_pull_apps()
    if published:
        conn.executemany(
            f"INSERT INTO {PUBLISHED_PULLS} VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",  # noqa: S608 - fixed name
            [
                (
                    r.source,
                    r.stream,
                    r.account_id,
                    r.pull_id,
                    data_pull_id(r),
                    r.pulled_at,
                    r.source_revision,
                    r.window_start,
                    r.window_end,
                    pull_app_ref(r, apps),
                )
                for r in published
            ],
        )
    names = []
    schemas = declared_raw_schemas() if declared is None else declared
    for view in sorted(files):
        paths = sorted(files[view])
        if not paths:
            continue
        whole = [p for p in paths if p not in partial]
        selects = [_read_parquet(whole)] if whole else []
        selects += [
            f"{_read_parquet([p])} WHERE pull_id IN ({', '.join(_literal(i) for i in partial[p])})"
            for p in paths
            if p in partial
        ]
        # a declared stream always has its declared columns, NULL in files written before they existed
        # (e.g. the demo's narrower day files next to a connector's)
        if view in schemas:
            selects.append(_empty_select(schemas[view]))
        _create_view(conn, view, " UNION ALL BY NAME ".join(selects), app_keys.get(view))
        names.append(f"raw.{view}")
    for view, schema in sorted(schemas.items()):
        if f"raw.{view}" not in names:
            _create_view(conn, view, _empty_select(schema), app_keys.get(view))
    for view, spec in sorted(replacements.items()):
        if f"raw.{view}" in names or view in schemas:
            source, _, stream = view.partition("__")
            columns = [str(r[0]) for r in conn.execute(f"DESCRIBE raw.{quote_identifier(view)}").fetchall()]
            body = current_sql(view, source, stream, spec, columns)
            conn.execute(f"CREATE OR REPLACE VIEW raw.{quote_identifier(current_view(view))} AS {body}")
    return tuple(names)


def referenced_lake_files(conn: duckdb.DuckDBPyConnection) -> frozenset[Path]:
    """The Parquet files the ``raw`` views of this database read."""
    rows = conn.execute("SELECT sql FROM duckdb_views() WHERE schema_name = 'raw'").fetchall()
    return frozenset(
        Path(m.group(1).replace("''", "'")) for (sql,) in rows for m in _PARQUET_LITERAL.finditer(sql or "")
    )


def lake_files_in_use(data_dir: Path) -> frozenset[Path] | None:
    """Every lake file the warehouse of ``data_dir``, a rebuild in progress (its ``.rebuild.tmp``) and the
    published generations read.

    None when one of them cannot be opened (the writer holds it, or a generation is being written): then
    no reader can be ruled out and nothing may be deleted.
    """
    published = data_dir / PUBLISHED_DIR
    building = rebuild_tmp(data_dir / WAREHOUSE_FILE)
    if building.with_name(building.name + ".wal").exists():
        return None  # a rebuild is writing its database: the files it names are not known yet (P11.30)
    databases = [data_dir / WAREHOUSE_FILE, building]
    if published.is_dir():
        databases += sorted(p for p in published.iterdir() if p.name.endswith((".duckdb", ".partial")))
    files: set[Path] = set()
    for db in databases:
        if not db.exists():
            continue
        try:
            with duckdb.connect(str(db), read_only=True) as conn:
                files |= referenced_lake_files(conn)
        except duckdb.Error:
            return None
    return frozenset(files)


def rebuild_tmp(target: Path) -> Path:
    """The database ``rebuild_warehouse`` writes before it replaces ``target``; a reader of lake files too."""
    return target.with_name(f".{target.name}.rebuild.tmp")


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
    declared: Mapping[str, pa.Schema] | None = None,
    actions: Sequence[AppliedChange] = (),
    limits: BuildLimits | None = None,
    live_reads: Sequence[LiveReadField] = (),
) -> RebuildResult:
    """Build ``target`` from the lake from scratch; the old file is replaced only on success.

    ``projects`` (the project model of ``state.sqlite``) is published before the models run, so every
    ``project_id`` is derived from the current bindings (U-09), and the pulls of its deleted projects' lake
    accounts are left out of ``raw`` and ``meta.pulls`` (KR9); ``meta.capabilities`` is written from it
    (an empty table without projects). ``declared`` streams without a pull get
    empty stand-in views (default: ``declared_raw_schemas()``). ``actions`` (the applied changes of the
    action log, ``mia.state.action_log.applied_changes``) become ``core.mia_actions``, an empty table without
    them (P9.16); ``live_reads`` (``mia.state.live_reads.live_reads``) become ``hist.live_entity_reads``, an
    empty table without them (P9.18). ``limits`` bounds the build connection's threads and memory (default:
    ``default_build_limits()``, P11.29).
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
    tmp = rebuild_tmp(target)
    for leftover in (tmp, tmp.with_name(tmp.name + ".wal")):
        leftover.unlink(missing_ok=True)
    try:
        bounds = limits if limits is not None else default_build_limits()
        with duckdb.connect(str(tmp), config=bounds.config()) as conn:
            deleted = projects.deleted_accounts if projects is not None else ()
            views = attach_lake(conn, lake, declared, deleted)
            publish_lake_meta(conn, lake, deleted)
            publish_report_defs(conn)
            if projects is not None:
                publish_projects(conn, projects)
            publish_agent_report_defs(conn, projects)  # P14.24: after meta.pulls, which gives the ranges
            publish_capabilities(conn, projects)
            publish_actions(conn, actions)
            publish_live_reads(conn, live_reads)
            report = WarehouseBuilder(graph).build(conn)
            publish_as_of_macros(conn)  # P7.06: core_as_of.<table>(ts) over the hist versions
            if catalog is not None:
                publish_catalog(conn, catalog, report.not_built_reasons())
            conn.execute("CHECKPOINT")
        os.replace(tmp, target)
        target.with_name(target.name + ".wal").unlink(missing_ok=True)
    finally:
        for leftover in (tmp, tmp.with_name(tmp.name + ".wal")):
            leftover.unlink(missing_ok=True)
    return RebuildResult(target, views, report)
