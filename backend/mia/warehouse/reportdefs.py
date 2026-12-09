# SPDX-License-Identifier: AGPL-3.0-only

"""``meta.ga4_report_defs``: the GA4 report definitions ``core.ga4_report_rows`` refers to (P5.01).

One row per report definition MIA pulls on its schedule: the five defaults of the GA4 connector
(``mia.connectors.ga4.reports.DEFAULT_REPORTS``) with their dimensions, metrics and the request they make.
Written from Python on every warehouse build, so a rebuild yields the same rows (T-04). Agent-defined
reports (``source_query_ga4``, P5.02) are not in this portfolio table: they are per project.

``core.ga4_agent_report_defs`` (P14.24): every agent definition a project ran or saved with
``source_query_ga4`` (``state.sqlite`` ``ga4_saved_reports``, copied like ``core.projects``), with its kind,
dimensions, metrics, filters, range and the ranges that have complete pulls in the lake (``meta.pulls`` of
``ga4/agent_reports``, account ``<property>:<report_def_id>``). It carries ``project_id``, so the sandbox
keeps each project's definitions to that project (U-09).
"""

import json
from collections.abc import Mapping
from typing import Any, Final

import duckdb

from mia.state.projects import ProjectSnapshot
from mia.warehouse.builder import ALL, Partitions

GA4_REPORT_DEFS: Final = "meta.ga4_report_defs"
_DDL: Final = """CREATE OR REPLACE TABLE meta.ga4_report_defs (
    report_def_id VARCHAR NOT NULL, title VARCHAR NOT NULL, origin VARCHAR NOT NULL, stream VARCHAR NOT NULL,
    dimensions VARCHAR[] NOT NULL, metrics VARCHAR[] NOT NULL, cohort BOOLEAN NOT NULL,
    definition_json VARCHAR NOT NULL)"""


def publish_report_defs(conn: duckdb.DuckDBPyConnection) -> dict[str, Partitions]:
    """(Re)write ``meta.ga4_report_defs`` in one transaction; returns it as changed (``ALL``)."""
    from mia.connectors.ga4.reports import DEFAULT_REPORTS  # the connectors load lazily

    rows = [
        (
            r.report_def_id,
            r.title,
            "default",
            f"ga4/{r.stream}",
            list(r.dimensions),
            list(r.metrics),
            r.cohort,
            json.dumps(r.definition(), separators=(",", ":"), sort_keys=True),
        )
        for r in DEFAULT_REPORTS
    ]
    conn.execute("BEGIN TRANSACTION")
    try:
        conn.execute("CREATE SCHEMA IF NOT EXISTS meta")
        conn.execute(_DDL)
        conn.executemany(f"INSERT INTO {GA4_REPORT_DEFS} VALUES (?, ?, ?, ?, ?, ?, ?, ?)", rows)  # noqa: S608 - fixed name
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    conn.execute("COMMIT")
    return {GA4_REPORT_DEFS: ALL}


GA4_AGENT_REPORT_DEFS: Final = "core.ga4_agent_report_defs"
_AGENT_DDL: Final = """CREATE OR REPLACE TABLE core.ga4_agent_report_defs (
    project_id VARCHAR NOT NULL, property_id VARCHAR NOT NULL, report_def_id VARCHAR NOT NULL,
    kind VARCHAR NOT NULL, title VARCHAR NOT NULL, saved BOOLEAN NOT NULL, scheduled BOOLEAN NOT NULL,
    dimensions VARCHAR[] NOT NULL, metrics VARCHAR[] NOT NULL, dimension_filter VARCHAR, steps VARCHAR,
    open_funnel BOOLEAN, last_days BIGINT, start_date DATE, end_date DATE, row_limit BIGINT,
    ranges VARCHAR[] NOT NULL, definition_json VARCHAR NOT NULL, created_at TIMESTAMPTZ NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL)"""
_RANGES_SQL: Final = """UPDATE core.ga4_agent_report_defs AS d SET ranges = coalesce((
    SELECT list_sort(list_distinct(list(strftime(p.window_start, '%Y-%m-%d') || '..'
        || strftime(p.window_end, '%Y-%m-%d'))))
    FROM meta.pulls AS p
    WHERE p.source = 'ga4' AND p.stream = 'agent_reports' AND p.complete
      AND p.window_start IS NOT NULL AND p.window_end IS NOT NULL
      AND p.account_id = d.property_id || ':' || d.report_def_id), [])"""


def definition_parts(definition_json: str) -> dict[str, Any]:
    """The listed parts of a stored agent definition (``AgentReport.to_json``): its dimensions, metrics,
    filter (report) or steps (funnel) as canonical JSON, and its range (fixed days or ``last_days``)."""
    raw: Mapping[str, Any] = json.loads(definition_json)

    def compact(value: object) -> str | None:
        if value is None:
            return None
        return json.dumps(value, separators=(",", ":"), sort_keys=True, ensure_ascii=False)

    last_days = raw.get("last_days")
    return {
        "dimensions": list(raw.get("dimensions") or []),
        "metrics": list(raw.get("metrics") or []),
        "dimension_filter": compact(raw.get("dimension_filter")),
        "steps": compact(raw.get("steps")),
        "open_funnel": raw.get("open_funnel"),
        "last_days": last_days,
        "start_date": raw.get("start_date"),
        "end_date": raw.get("end_date"),
        "row_limit": raw.get("limit"),
        "date_range": f"last_days={last_days}"
        if last_days is not None
        else f"{raw.get('start_date')}..{raw.get('end_date')}",
    }


def _has_pulls_table(conn: duckdb.DuckDBPyConnection) -> bool:
    row = conn.execute(
        "SELECT count(*) FROM duckdb_tables() WHERE database_name = current_database()"
        " AND schema_name = 'meta' AND table_name = 'pulls'"
    ).fetchone()
    return bool(row and row[0])


def publish_agent_report_defs(conn: duckdb.DuckDBPyConnection, snapshot: ProjectSnapshot | None) -> None:
    """(Re)write ``core.ga4_agent_report_defs`` from ``snapshot`` in one transaction (empty without one);
    run after ``meta.pulls`` is published, which gives each definition its pulled ranges."""
    rows: list[tuple[object, ...]] = []
    for d in snapshot.ga4_definitions if snapshot is not None else ():
        parts = definition_parts(d.definition_json)
        rows.append(
            (
                d.project_id,
                d.property_id,
                d.report_def_id,
                d.kind,
                d.title,
                d.saved,
                d.scheduled,
                parts["dimensions"],
                parts["metrics"],
                parts["dimension_filter"],
                parts["steps"],
                parts["open_funnel"],
                parts["last_days"],
                parts["start_date"],
                parts["end_date"],
                parts["row_limit"],
                [],
                d.definition_json,
                d.created_at,
                d.updated_at,
            )
        )
    conn.execute("BEGIN TRANSACTION")
    try:
        conn.execute("CREATE SCHEMA IF NOT EXISTS core")
        conn.execute(_AGENT_DDL)
        if rows:
            marks = ", ".join("?" for _ in rows[0])
            conn.executemany(f"INSERT INTO {GA4_AGENT_REPORT_DEFS} VALUES ({marks})", rows)  # noqa: S608 - fixed name
            if _has_pulls_table(conn):
                conn.execute(_RANGES_SQL)
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    conn.execute("COMMIT")
