# SPDX-License-Identifier: AGPL-3.0-only

"""App registry: a project's iOS and Android apps (P2.04, J-03, U-09).

Revision ID: 0009
Revises: 0008
"""

import sqlalchemy as sa
from alembic import op

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "apps",
        sa.Column("app_id", sa.Text(), primary_key=True),
        sa.Column(
            "project_id",
            sa.Text(),
            sa.ForeignKey("projects.project_id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("platform", sa.Text(), nullable=False),
        sa.Column("bundle_id", sa.Text(), nullable=True),
        sa.Column("package_name", sa.Text(), nullable=True),
        sa.Column("apple_adam_id", sa.Text(), nullable=True),
        sa.Column(
            "connection_id",
            sa.Text(),
            sa.ForeignKey("connections.connection_id", ondelete="RESTRICT"),
            nullable=True,
        ),
        sa.Column("created_at", sa.Text(), nullable=False),
        sa.CheckConstraint("platform IN ('ios', 'android')", name="ck_apps_platform"),
        sa.CheckConstraint(
            "(platform = 'ios' AND bundle_id IS NOT NULL AND package_name IS NULL)"
            " OR (platform = 'android' AND package_name IS NOT NULL AND bundle_id IS NULL"
            " AND apple_adam_id IS NULL)",
            name="ck_apps_store_key",
        ),
    )
    op.create_index("ix_apps_project_id", "apps", ["project_id"])
    op.create_index(
        "ux_apps_bundle_id", "apps", ["bundle_id"], unique=True, sqlite_where=sa.text("bundle_id IS NOT NULL")
    )
    op.create_index(
        "ux_apps_package_name",
        "apps",
        ["package_name"],
        unique=True,
        sqlite_where=sa.text("package_name IS NOT NULL"),
    )
    op.create_index(
        "ux_apps_apple_adam_id",
        "apps",
        ["apple_adam_id"],
        unique=True,
        sqlite_where=sa.text("apple_adam_id IS NOT NULL"),
    )


def downgrade() -> None:
    """Migrations are forward-only (T-05)."""
    raise NotImplementedError("state migrations are forward-only")
