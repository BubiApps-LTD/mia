# SPDX-License-Identifier: AGPL-3.0-only

"""``as_of`` table macros (V-02, ADR-0026, docs/data/hist-layer.md): ``core_as_of.<table>(ts)``.

Every ``core.<table>`` whose versions model ``hist.<table>_versions`` carries the validity interval
(``valid_from``/``valid_to``, derived by the model from the pull records) gets a persisted table macro::

    core_as_of.<table>(mia_as_of) = SELECT <the columns of core.<table>, in order>
                                    FROM hist.<table>_versions
                                    WHERE valid_from <= mia_as_of AND valid_to > mia_as_of

i.e. ``core`` as it was with only the complete pulls made up to that instant. A version that never won its
unit (a stale out-of-order download) has no interval and never appears; at the newest ``pulled_at`` the
macro equals ``core``. The macros live in the warehouse, so ``COPY FROM DATABASE`` copies them into every
published generation, where the locked ``READ_ONLY`` query worker runs them (the worker cannot create
macros). Agents never name them: the sandbox compiler rewrites ``core.<table>`` into the macro call when
``sql_query`` gets ``as_of`` (``mia.mcp.sandbox.compiler``).

A versions table missing one of the ``core`` table's columns is a model error and fails the build, so a
macro never returns a different shape than ``core``.
"""

from typing import Final

import duckdb

AS_OF_SCHEMA: Final = "core_as_of"
VERSIONS_SUFFIX: Final = "_versions"
PARAMETER: Final = "mia_as_of"
INTERVAL_COLUMNS: Final = ("valid_from", "valid_to")


class AsOfModelError(ValueError):
    """A ``hist.<table>_versions`` model whose columns cannot reproduce ``core.<table>``."""


def _quote(identifier: str) -> str:
    return '"' + identifier.replace('"', '""') + '"'


def _columns(conn: duckdb.DuckDBPyConnection) -> dict[str, list[str]]:
    rows = conn.execute(
        "SELECT schema_name, table_name, column_name FROM duckdb_columns()"
        " WHERE database_name = current_database() AND schema_name IN ('core', 'hist')"
        " ORDER BY schema_name, table_name, column_index"
    ).fetchall()
    out: dict[str, list[str]] = {}
    for schema, table, column in rows:
        out.setdefault(f"{schema}.{table}", []).append(str(column))
    return out


def as_of_tables(columns: dict[str, list[str]]) -> dict[str, tuple[str, ...]]:
    """``core`` tables that have an interval-carrying versions table → the columns of the ``core`` table."""
    out: dict[str, tuple[str, ...]] = {}
    for relation, core_columns in sorted(columns.items()):
        schema, _, table = relation.partition(".")
        if schema != "core":
            continue
        versions = columns.get(f"hist.{table}{VERSIONS_SUFFIX}")
        if versions is None or not all(c in versions for c in INTERVAL_COLUMNS):
            continue
        missing = [c for c in core_columns if c not in versions]
        if missing:
            raise AsOfModelError(
                f"hist.{table}{VERSIONS_SUFFIX} lacks the core.{table} columns {', '.join(missing)}"
            )
        out[table] = tuple(core_columns)
    return out


def macro_sql(table: str, columns: tuple[str, ...]) -> str:
    select = ", ".join(_quote(c) for c in columns)
    return (
        f"CREATE OR REPLACE MACRO {AS_OF_SCHEMA}.{_quote(table)}({PARAMETER}) AS TABLE "  # noqa: S608 - catalog identifiers, quoted
        f"SELECT {select} FROM hist.{_quote(table + VERSIONS_SUFFIX)} "
        f"WHERE valid_from <= {PARAMETER} AND valid_to > {PARAMETER}"
    )


def publish_as_of_macros(conn: duckdb.DuckDBPyConnection) -> tuple[str, ...]:
    """Create ``core_as_of.<table>`` for every ``core`` table with versions; returns the tables, sorted."""
    tables = as_of_tables(_columns(conn))
    conn.execute(f"DROP SCHEMA IF EXISTS {AS_OF_SCHEMA} CASCADE")
    conn.execute(f"CREATE SCHEMA {AS_OF_SCHEMA}")
    for table, columns in tables.items():
        conn.execute(macro_sql(table, columns))
    return tuple(tables)
