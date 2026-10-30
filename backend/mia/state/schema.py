# SPDX-License-Identifier: AGPL-3.0-only

"""SQLAlchemy Core tables of ``state.sqlite`` at the head revision.

Revisions under ``backend/migrations/versions`` create these tables with their own frozen DDL; this module
is what the code queries. ``tests/unit/test_state.py`` fails when the two drift apart.
"""

from sqlalchemy import Column, Index, Integer, LargeBinary, MetaData, Table, Text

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
