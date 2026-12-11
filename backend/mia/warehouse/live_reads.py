# SPDX-License-Identifier: AGPL-3.0-only

"""The live entity reads in the warehouse (P9.18): ``hist.live_entity_reads``.

The writer copies the live reads ``live_entity_get`` served (``mia.state.live_reads.live_reads``) into
``hist.live_entity_reads`` before it runs the models, like ``core.mia_actions`` (``mia.warehouse.actions``);
``state.sqlite`` is never attached to DuckDB (S-02) and the rows hold no secret (U-08). The table always
exists (empty without reads). ``project_id`` is the project the read was made for (U-09): the sandbox keeps a
project's rows to that project. Values are the platform's own, as text; nothing is computed (U-01).
"""

from collections.abc import Sequence
from typing import Final

import duckdb

from mia.state.live_reads import LiveReadField

LIVE_ENTITY_READS: Final = "hist.live_entity_reads"

_DDL: Final = """CREATE OR REPLACE TABLE hist.live_entity_reads (
    read_id VARCHAR NOT NULL, project_id VARCHAR NOT NULL, connection_id VARCHAR NOT NULL,
    platform VARCHAR NOT NULL, entity_type VARCHAR NOT NULL, entity_id VARCHAR NOT NULL,
    campaign_id VARCHAR NOT NULL, field VARCHAR NOT NULL, value VARCHAR, read_at TIMESTAMPTZ NOT NULL)"""


def publish_live_reads(conn: duckdb.DuckDBPyConnection, reads: Sequence[LiveReadField] = ()) -> None:
    """(Re)write ``hist.live_entity_reads`` with ``reads`` in one transaction."""
    rows = [
        (
            r.read_id,
            r.project_id,
            r.connection_id,
            r.platform,
            r.entity_type,
            r.entity_id,
            r.campaign_id,
            r.field,
            r.value,
            r.read_at,
        )
        for r in reads
    ]
    conn.execute("BEGIN TRANSACTION")
    try:
        conn.execute("CREATE SCHEMA IF NOT EXISTS hist")
        conn.execute(_DDL)
        if rows:
            marks = ", ".join("?" for _ in rows[0])
            conn.executemany(f"INSERT INTO {LIVE_ENTITY_READS} VALUES ({marks})", rows)  # noqa: S608 - fixed
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    conn.execute("COMMIT")
