# SPDX-License-Identifier: AGPL-3.0-only

"""``meta.ga4_report_defs``: the GA4 report definitions ``core.ga4_report_rows`` refers to (P5.01).

One row per report definition MIA pulls on its schedule: the five defaults of the GA4 connector
(``mia.connectors.ga4.reports.DEFAULT_REPORTS``) with their dimensions, metrics and the request they make.
Written from Python on every warehouse build, so a rebuild yields the same rows (T-04). Agent-defined
reports (``source_query_ga4``, P5.02) are not in this portfolio table: they are saved per project in
``state.sqlite`` and the tool lists them (U-09).
"""

import json
from typing import Final

import duckdb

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
