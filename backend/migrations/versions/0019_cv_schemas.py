# SPDX-License-Identifier: AGPL-3.0-only

"""SKAN conversion value schemas entered in the panel, one row per app version (P6.11).

Revision ID: 0019
Revises: 0018
"""

import sqlalchemy as sa
from alembic import op

revision = "0019"
down_revision = "0018"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "cv_schemas",
        sa.Column("schema_id", sa.Text(), primary_key=True),
        sa.Column(
            "project_id",
            sa.Text(),
            sa.ForeignKey("projects.project_id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("app_id", sa.Text(), sa.ForeignKey("apps.app_id", ondelete="RESTRICT"), nullable=False),
        sa.Column("valid_from", sa.Text(), nullable=False),
        sa.Column("entries", sa.Text(), nullable=False),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("created_at", sa.Text(), nullable=False),
    )
    op.create_index("ux_cv_schemas_app_valid_from", "cv_schemas", ["app_id", "valid_from"], unique=True)
    op.create_index("ix_cv_schemas_project_id", "cv_schemas", ["project_id"])


def downgrade() -> None:
    """Migrations are forward-only (T-05)."""
    raise NotImplementedError("state migrations are forward-only")
