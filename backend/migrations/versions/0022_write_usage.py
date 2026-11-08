# SPDX-License-Identifier: AGPL-3.0-only

"""The write guardrail usage a deleted project's actions leave behind (KARAR review r1, S-05).

The daily action limit, the account daily increase limit and Meta's hourly budget change limit are
installation-wide safety limits counted from the action history. Deleting a project removes its history
(KR9), so ``delete_project`` first copies what its actions still hold into ``write_usage``: one row per
applied action of the last 24 hours (counted from its application) and per manual step not closed yet
(counted from the deletion). ``mia.actions.guardrails.reservation`` counts these rows for the same windows;
rows past the 24 hours are pruned on the next deletion. No project id is kept.

Revision ID: 0022
Revises: 0021
"""

import sqlalchemy as sa
from alembic import op

revision = "0022"
down_revision = "0021"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "write_usage",
        sa.Column("action_id", sa.Text(), primary_key=True),
        sa.Column("connection_id", sa.Text(), nullable=False),
        sa.Column("source", sa.Text(), nullable=False),
        sa.Column("entity", sa.Text(), nullable=False),
        sa.Column("action_type", sa.Text(), nullable=False),
        sa.Column("budget_increase", sa.Text(), nullable=True),
        sa.Column("budget_currency", sa.Text(), nullable=True),
        sa.Column("counted_from", sa.Text(), nullable=False),
    )
    op.create_index("ix_write_usage_counted_from", "write_usage", ["counted_from"])


def downgrade() -> None:
    """Migrations are forward-only (T-05)."""
    raise NotImplementedError("state migrations are forward-only")
