# SPDX-License-Identifier: AGPL-3.0-only

"""The project model in the warehouse (U-09, ADR-0021): ``core.projects``, ``core.connections``,
``core.project_bindings``, ``core.apps`` (the app registry, P2.04), ``core.project_repos`` (P8.01) and
``core.user_cv_schemas`` (conversion value schemas entered in the panel, one row per entry, P6.11).

The writer copies the rows of ``state.sqlite`` (``mia.state.projects``) into these tables before it
runs the models; ``state.sqlite`` itself is never attached to DuckDB (S-02) and ``core.connections`` has
no credential column (U-08). They are external inputs of the model graph: ``link.campaign_app``
(``warehouse/sql/link/campaign_app.sql``) reads the campaign bindings, and every fact model derives its
``project_id`` by joining it, so ``project_id`` is never stored in raw.

``publish_projects`` returns the tables whose content changed, each marked ``ALL``; passing that to
``WarehouseBuilder.run`` recomputes ``link.campaign_app`` and every model downstream of it, so a
re-bound campaign's whole history moves to its new project, the same result as a rebuild from raw.
"""

from typing import Final

import duckdb

from mia.state.projects import ProjectSnapshot
from mia.warehouse.builder import ALL, Partitions

PROJECTS: Final = "core.projects"
CONNECTIONS: Final = "core.connections"
BINDINGS: Final = "core.project_bindings"
APPS: Final = "core.apps"
REPOS: Final = "core.project_repos"
USER_CV_SCHEMAS: Final = "core.user_cv_schemas"
TABLES: Final = (PROJECTS, CONNECTIONS, BINDINGS, APPS, REPOS, USER_CV_SCHEMAS)

_DDL: Final = {
    PROJECTS: """CREATE OR REPLACE TABLE core.projects (
    project_id VARCHAR NOT NULL, name VARCHAR NOT NULL, aliases VARCHAR[] NOT NULL, description VARCHAR,
    reporting_currency_hint VARCHAR, created_at TIMESTAMPTZ NOT NULL)""",
    CONNECTIONS: """CREATE OR REPLACE TABLE core.connections (
    connection_id VARCHAR NOT NULL, source VARCHAR NOT NULL, level VARCHAR NOT NULL, owner_project_id VARCHAR,
    display_name VARCHAR NOT NULL, status VARCHAR NOT NULL, expires_at TIMESTAMPTZ)""",
    BINDINGS: """CREATE OR REPLACE TABLE core.project_bindings (
    project_id VARCHAR NOT NULL, connection_id VARCHAR NOT NULL, source VARCHAR NOT NULL,
    selector_type VARCHAR NOT NULL, selector_value VARCHAR NOT NULL, method VARCHAR NOT NULL)""",
    APPS: """CREATE OR REPLACE TABLE core.apps (
    app_id VARCHAR NOT NULL, project_id VARCHAR NOT NULL, name VARCHAR NOT NULL, platform VARCHAR NOT NULL,
    bundle_id VARCHAR, package_name VARCHAR, apple_adam_id VARCHAR, created_at TIMESTAMPTZ NOT NULL)""",
    REPOS: """CREATE OR REPLACE TABLE core.project_repos (
    project_id VARCHAR NOT NULL, repo VARCHAR NOT NULL, default_branch VARCHAR NOT NULL,
    paths VARCHAR[] NOT NULL, role VARCHAR NOT NULL, connection_id VARCHAR NOT NULL,
    created_at TIMESTAMPTZ NOT NULL)""",
    USER_CV_SCHEMAS: """CREATE OR REPLACE TABLE core.user_cv_schemas (
    schema_id VARCHAR NOT NULL, project_id VARCHAR NOT NULL, app_id VARCHAR NOT NULL,
    valid_from TIMESTAMPTZ NOT NULL, note VARCHAR, entry_index BIGINT NOT NULL,
    postback_window BIGINT NOT NULL, fine_value BIGINT, coarse_value VARCHAR, meaning VARCHAR NOT NULL,
    created_at TIMESTAMPTZ NOT NULL)""",
}


def _rows(snapshot: ProjectSnapshot) -> dict[str, list[tuple[object, ...]]]:
    return {
        PROJECTS: [
            (
                p.project_id,
                p.name,
                list(p.aliases),
                p.description,
                p.reporting_currency_hint,
                p.created_at,
            )
            for p in snapshot.projects
        ],
        CONNECTIONS: [
            (
                c.connection_id,
                c.source,
                c.level,
                c.owner_project_id,
                c.display_name,
                c.status,
                c.expires_at,
            )
            for c in snapshot.connections
        ],
        BINDINGS: [
            (b.project_id, b.connection_id, b.source, b.selector_type, b.selector_value, b.method)
            for b in snapshot.bindings
        ],
        APPS: [
            (
                a.app_id,
                a.project_id,
                a.name,
                a.platform,
                a.bundle_id,
                a.package_name,
                a.apple_adam_id,
                a.created_at,
            )
            for a in snapshot.apps
        ],
        REPOS: [
            (
                r.project_id,
                r.repo,
                r.default_branch,
                list(r.paths),
                r.role,
                r.connection_id,
                r.created_at,
            )
            for r in snapshot.repos
        ],
        USER_CV_SCHEMAS: [
            (
                v.schema_id,
                v.project_id,
                v.app_id,
                v.valid_from,
                v.note,
                index,
                e.postback_window,
                e.fine_value,
                e.coarse_value,
                e.meaning,
                v.created_at,
            )
            for v in snapshot.cv_schemas
            for index, e in enumerate(v.entries)
        ],
    }


def _exists(conn: duckdb.DuckDBPyConnection, table: str) -> bool:
    row = conn.execute(
        "SELECT count(*) FROM duckdb_tables() WHERE database_name = current_database()"
        " AND schema_name || '.' || table_name = $1",
        [table],
    ).fetchone()
    return bool(row and row[0])


def _same(conn: duckdb.DuckDBPyConnection, left: str, right: str) -> bool:
    """Equal multisets of rows, compared inside DuckDB (no round trip of TIMESTAMPTZ values)."""
    row = conn.execute(
        f"SELECT (SELECT count(*) FROM (FROM {left} EXCEPT ALL FROM {right}))"  # noqa: S608 - fixed names
        f" + (SELECT count(*) FROM (FROM {right} EXCEPT ALL FROM {left}))"
    ).fetchone()
    return row is not None and row[0] == 0


def publish_projects(conn: duckdb.DuckDBPyConnection, snapshot: ProjectSnapshot) -> dict[str, Partitions]:
    """(Re)write the project tables in one transaction; returns the changed ones as ``ALL``."""
    changed: dict[str, Partitions] = {}
    conn.execute("BEGIN TRANSACTION")
    try:
        conn.execute("CREATE SCHEMA IF NOT EXISTS core")
        for table, rows in _rows(snapshot).items():
            existed = _exists(conn, table)
            if existed:
                conn.execute(f"CREATE OR REPLACE TEMP TABLE _mia_before AS FROM {table}")
            conn.execute(_DDL[table])
            if rows:
                marks = ", ".join("?" for _ in rows[0])
                conn.executemany(f"INSERT INTO {table} VALUES ({marks})", rows)  # noqa: S608 - fixed names
            if not existed or not _same(conn, "_mia_before", table):
                changed[table] = ALL
            if existed:
                conn.execute("DROP TABLE _mia_before")
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    conn.execute("COMMIT")
    return changed
