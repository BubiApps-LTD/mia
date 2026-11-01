# SPDX-License-Identifier: AGPL-3.0-only

"""Repo sync state: one row per local shallow clone under ``<data>/repos`` (P8.02).

Revision ID: 0013
Revises: 0012
"""

import sqlalchemy as sa
from alembic import op

revision = "0013"
down_revision = "0012"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "repo_syncs",
        sa.Column("repo", sa.Text(), primary_key=True),
        sa.Column("log_depth", sa.Integer(), nullable=False, server_default=sa.text("500")),
        sa.Column("status", sa.Text(), nullable=False, server_default=sa.text("'never'")),
        sa.Column("connection_id", sa.Text()),
        sa.Column("branch", sa.Text()),
        sa.Column("head_commit", sa.Text()),
        sa.Column("commits", sa.Integer()),
        sa.Column("synced_at", sa.Text()),
        sa.Column("attempted_at", sa.Text()),
        sa.Column("error", sa.Text()),
        sa.CheckConstraint("status IN ('never', 'ok', 'failed')", name="ck_repo_syncs_status"),
        sa.CheckConstraint("log_depth BETWEEN 1 AND 10000", name="ck_repo_syncs_log_depth"),
    )


def downgrade() -> None:
    """Migrations are forward-only (T-05)."""
    raise NotImplementedError("state migrations are forward-only")
