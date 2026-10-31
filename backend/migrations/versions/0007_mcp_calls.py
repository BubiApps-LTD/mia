# SPDX-License-Identifier: AGPL-3.0-only

"""MCP audit: one row per tool call, no secrets (P3.12, docs/mcp/server.md#audit-and-observability).

Revision ID: 0007
Revises: 0006
"""

import sqlalchemy as sa
from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "mcp_calls",
        sa.Column("call_id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("called_at", sa.Text(), nullable=False),
        sa.Column("token_id", sa.Text(), nullable=True),
        sa.Column("tool", sa.Text(), nullable=False),
        sa.Column("arguments", sa.Text(), nullable=False),
        sa.Column("duration_ms", sa.Integer(), nullable=False),
        sa.Column("row_count", sa.Integer(), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
    )
    op.create_index("ix_mcp_calls_token_id", "mcp_calls", ["token_id", "call_id"])


def downgrade() -> None:
    """Migrations are forward-only (T-05)."""
    raise NotImplementedError("state migrations are forward-only")
