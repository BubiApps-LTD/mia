# SPDX-License-Identifier: AGPL-3.0-only

"""MIA's own applied writes in the warehouse (P9.16): ``core.mia_actions``.

The writer copies the applied changes of the action log (``mia.state.action_log.applied_changes``) into
``core.mia_actions`` before it runs the models, like the project tables (``mia.warehouse.projects``);
``state.sqlite`` is never attached to DuckDB (S-02) and the rows hold no secret (U-08). The table always
exists (empty without applied actions), so ``hist.ad_entity_changes``, which lists its rows as
``evidence = mia_action:<id>`` next to the change events and snapshot diffs, never waits for it.
``project_id`` is the proposal's project (U-09): the sandbox keeps a project's rows to that project.
"""

from collections.abc import Sequence
from typing import Final

import duckdb

from mia.state.action_log import AppliedChange

MIA_ACTIONS: Final = "core.mia_actions"

_DDL: Final = """CREATE OR REPLACE TABLE core.mia_actions (
    action_id VARCHAR NOT NULL, proposal_id VARCHAR NOT NULL, project_id VARCHAR NOT NULL,
    connection_id VARCHAR NOT NULL, platform VARCHAR NOT NULL, entity_type VARCHAR NOT NULL,
    entity_id VARCHAR NOT NULL, campaign_id VARCHAR NOT NULL, action_type VARCHAR NOT NULL,
    status VARCHAR NOT NULL, field VARCHAR NOT NULL, old_value VARCHAR, new_value VARCHAR,
    sent_at TIMESTAMPTZ, applied_at TIMESTAMPTZ NOT NULL, read_back VARCHAR)"""


def publish_actions(conn: duckdb.DuckDBPyConnection, changes: Sequence[AppliedChange] = ()) -> None:
    """(Re)write ``core.mia_actions`` with ``changes`` in one transaction."""
    rows = [
        (
            c.action_id,
            c.proposal_id,
            c.project_id,
            c.connection_id,
            c.platform,
            c.entity_type,
            c.entity_id,
            c.campaign_id,
            c.action_type,
            c.status,
            c.field,
            c.old_value,
            c.new_value,
            c.sent_at,
            c.applied_at,
            c.read_back,
        )
        for c in changes
    ]
    conn.execute("BEGIN TRANSACTION")
    try:
        conn.execute("CREATE SCHEMA IF NOT EXISTS core")
        conn.execute(_DDL)
        if rows:
            marks = ", ".join("?" for _ in rows[0])
            conn.executemany(f"INSERT INTO {MIA_ACTIONS} VALUES ({marks})", rows)  # noqa: S608 - fixed name
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    conn.execute("COMMIT")
