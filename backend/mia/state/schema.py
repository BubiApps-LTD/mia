# SPDX-License-Identifier: AGPL-3.0-only

"""SQLAlchemy Core tables of ``state.sqlite`` at the head revision.

Revisions under ``backend/migrations/versions`` create these tables with their own frozen DDL; this module
is what the code queries. ``tests/unit/test_state.py`` fails when the two drift apart.
"""

from sqlalchemy import Column, Index, Integer, LargeBinary, MetaData, Table, Text, text

metadata = MetaData()

settings = Table(
    "settings",
    metadata,
    Column("key", Text, primary_key=True),
    Column("value", Text, nullable=False),  # JSON text
    Column("updated_at", Text, nullable=False),  # ISO 8601 UTC, e.g. 2026-10-30T21:10:00Z
)

vault_records = Table(
    "vault_records",
    metadata,
    Column("record_id", Text, primary_key=True),
    Column("key_id", Text, nullable=False),
    Column("wrapped_key", LargeBinary, nullable=False),
    Column("ciphertext", LargeBinary, nullable=False),
    Column("version", Integer, nullable=False),
    Index("ix_vault_records_key_id", "key_id"),
)

# --- scheduler (revision 0002, P1.10) ------------------------------------------------------------------

jobs = Table(
    "jobs",
    metadata,
    Column("job_id", Integer, primary_key=True, autoincrement=True),
    Column("kind", Text, nullable=False),  # pull / backfill / gap_fill / gap_scan
    Column("source_id", Text, nullable=False),
    Column("stream", Text, nullable=False),
    Column("window_start", Text),  # ISO date, inclusive; NULL = the connector's cursor decides
    Column("window_end", Text),  # ISO date, inclusive
    Column("priority", Integer, nullable=False),  # lower runs first
    Column("status", Text, nullable=False),  # queued / running / done / failed
    Column("attempts", Integer, nullable=False),
    Column("not_before", Text, nullable=False),  # ISO 8601 UTC
    Column("dedupe_key", Text, nullable=False),
    Column("created_at", Text, nullable=False),
    Column("started_at", Text),
    Column("finished_at", Text),
    Column("error", Text),  # redacted (S-01)
    Index("ix_jobs_ready", "status", "priority", "not_before"),
    Index(
        "ux_jobs_active_dedupe",
        "dedupe_key",
        unique=True,
        sqlite_where=text("status IN ('queued', 'running')"),
    ),
)

stream_schedule = Table(
    "stream_schedule",
    metadata,
    Column("source_id", Text, primary_key=True),
    Column("stream", Text, primary_key=True),
    Column("next_due", Text, nullable=False),  # ISO 8601 UTC
)

# Source of `meta.gaps` (V-06): open gaps are re-queued, permanent ones closed with the retention window.
gaps = Table(
    "gaps",
    metadata,
    Column("source_id", Text, primary_key=True),
    Column("stream", Text, primary_key=True),
    Column("source_date", Text, primary_key=True),  # ISO date
    Column("status", Text, nullable=False),  # open / permanent
    Column("reason", Text, nullable=False),
    Column("detected_at", Text, nullable=False),
    Column("updated_at", Text, nullable=False),
)
