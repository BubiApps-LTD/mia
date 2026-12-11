# SPDX-License-Identifier: AGPL-3.0-only

"""The rows of one ``ga4/agent_reports`` pull as ``hist.ga4_report_rows_versions`` serves them (P15.18).

``source_query_ga4`` answers from the rows its own pull wrote, before any warehouse publish holds them
(ADR-0048). For one pull the hist model is a pure projection of the raw rows
(``warehouse/sql/hist/ga4_report_rows_versions.sql``: ``dimensions_json`` is renamed ``dimensions`` and
``value`` is cast to ``DECIMAL(38, 9)``), so the same projection runs here with DuckDB's own cast and
ordering over the in-memory Arrow batch: the page equals what the published read returns later. It is an
in-memory DuckDB with no database file and no agent SQL: nothing writes ``mia.duckdb`` (T-01), and no value
is computed (U-01).
"""

from collections.abc import Sequence
from typing import Final

import duckdb
import pyarrow as pa

PULL_COLUMNS: Final = {
    "source_date": "source_date",
    "range_start": "range_start",
    "range_end": "range_end",
    "dimensions": "dimensions_json",
    "metric": "metric",
    "metric_type": "metric_type",
    "value": "CAST(value AS DECIMAL(38, 9))",
    "currency": "currency",
    "thresholded": "thresholded",
    "sampled": "sampled",
    "other_row_loss": "other_row_loss",
    "other_row": "other_row",
    "source_tz": "source_tz",
    "cohort_nth_day": "cohort_nth_day",
    "samples_read_count": "samples_read_count",
    "sampling_space_size": "sampling_space_size",
    "property_id": "property_id",
    "report_def_id": "report_def_id",
}
"""Each served column of ``hist.ga4_report_rows_versions`` that one pull's raw rows give, as the model
projects it."""


def pull_rows(batch: pa.RecordBatch, columns: Sequence[str]) -> list[tuple[object, ...]]:
    """``columns`` of the pull's rows, ordered by ``(source_date, dimensions, metric)`` like the tool's read
    of ``hist.ga4_report_rows_versions``."""
    unknown = [c for c in columns if c not in PULL_COLUMNS]
    if unknown:
        raise ValueError(f"not a column of one agent pull: {', '.join(unknown)}")
    select = ", ".join(f"{PULL_COLUMNS[c]} AS {c}" for c in columns)
    sql = (
        f"SELECT {select} FROM pull "  # noqa: S608 - fixed names from PULL_COLUMNS
        "ORDER BY source_date, dimensions_json, metric"
    )
    with duckdb.connect(":memory:") as conn:
        conn.register("pull", pa.Table.from_batches([batch], schema=batch.schema))
        return [tuple(r) for r in conn.execute(sql).fetchall()]
