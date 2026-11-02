# SPDX-License-Identifier: AGPL-3.0-only

"""Project ↔ repo binding: a project's GitHub repositories with monorepo paths and role (P8.01).

Revision ID: 0012
Revises: 0011
"""

import sqlalchemy as sa
from alembic import op

revision = "0012"
down_revision = "0011"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "project_repos",
        sa.Column(
            "project_id",
            sa.Text(),
            sa.ForeignKey("projects.project_id", ondelete="RESTRICT"),
            primary_key=True,
        ),
        sa.Column("repo", sa.Text(), primary_key=True),
        sa.Column(
            "connection_id",
            sa.Text(),
            sa.ForeignKey("connections.connection_id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("default_branch", sa.Text(), nullable=False),
        sa.Column("paths", sa.Text(), nullable=False),
        sa.Column("role", sa.Text(), nullable=False),
        sa.Column("created_at", sa.Text(), nullable=False),
        sa.CheckConstraint("role IN ('app', 'backend', 'shared')", name="ck_project_repos_role"),
    )
    op.create_index("ix_project_repos_connection_id", "project_repos", ["connection_id"])


def downgrade() -> None:
    """Migrations are forward-only (T-05)."""
    raise NotImplementedError("state migrations are forward-only")
