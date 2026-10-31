# SPDX-License-Identifier: AGPL-3.0-only

"""Published generations and the current-generation pointer (P1.09, T-01, ADR-0022/ADR-0025).

Revision ID: 0004
Revises: 0003
"""

import sqlalchemy as sa
from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "generations",
        sa.Column("n", sa.Integer(), primary_key=True, autoincrement=False),
        sa.Column("file", sa.Text(), nullable=False),
        sa.Column("size_bytes", sa.Integer(), nullable=False),
        sa.Column("published_at", sa.Text(), nullable=False),
        sa.Column("pruned_at", sa.Text(), nullable=True),
    )
    op.create_table(
        "current_generation",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=False),
        sa.Column("n", sa.Integer(), sa.ForeignKey("generations.n", ondelete="RESTRICT"), nullable=False),
        sa.Column("switched_at", sa.Text(), nullable=False),
        sa.CheckConstraint("id = 1", name="ck_current_generation_single_row"),
    )


def downgrade() -> None:
    """Migrations are forward-only (T-05)."""
    raise NotImplementedError("state migrations are forward-only")
