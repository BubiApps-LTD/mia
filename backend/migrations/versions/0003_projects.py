# SPDX-License-Identifier: AGPL-3.0-only

"""Project model: projects, connections and project bindings (P1.08, U-09).

Revision ID: 0003
Revises: 0002
"""

import sqlalchemy as sa
from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "projects",
        sa.Column("project_id", sa.Text(), primary_key=True),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("aliases", sa.Text(), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("reporting_currency_hint", sa.Text(), nullable=True),
        sa.Column("created_at", sa.Text(), nullable=False),
    )
    op.create_table(
        "connections",
        sa.Column("connection_id", sa.Text(), primary_key=True),
        sa.Column("source", sa.Text(), nullable=False),
        sa.Column("level", sa.Text(), nullable=False),
        sa.Column(
            "owner_project_id",
            sa.Text(),
            sa.ForeignKey("projects.project_id", ondelete="RESTRICT"),
            nullable=True,
        ),
        sa.Column("display_name", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("expires_at", sa.Text(), nullable=True),
        sa.Column("created_at", sa.Text(), nullable=False),
    )
    op.create_table(
        "project_bindings",
        sa.Column(
            "project_id",
            sa.Text(),
            sa.ForeignKey("projects.project_id", ondelete="RESTRICT"),
            primary_key=True,
        ),
        sa.Column(
            "connection_id",
            sa.Text(),
            sa.ForeignKey("connections.connection_id", ondelete="RESTRICT"),
            primary_key=True,
        ),
        sa.Column("selector_type", sa.Text(), primary_key=True),
        sa.Column("selector_value", sa.Text(), primary_key=True),
        sa.Column("method", sa.Text(), nullable=False),
        sa.Column("created_at", sa.Text(), nullable=False),
    )
    op.create_index(
        "ux_project_bindings_one_project_per_campaign",
        "project_bindings",
        ["connection_id", "selector_type", "selector_value"],
        unique=True,
        sqlite_where=sa.text("selector_type = 'campaign'"),
    )


def downgrade() -> None:
    """Migrations are forward-only (T-05)."""
    raise NotImplementedError("state migrations are forward-only")
