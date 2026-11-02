# SPDX-License-Identifier: AGPL-3.0-only

"""source_query_ga4: saved agent report definitions and the tool's GA4 quota ledger (P5.02).

Revision ID: 0011
Revises: 0010
"""

import sqlalchemy as sa
from alembic import op

revision = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "ga4_saved_reports",
        sa.Column(
            "project_id",
            sa.Text(),
            sa.ForeignKey("projects.project_id", ondelete="RESTRICT"),
            primary_key=True,
        ),
        sa.Column("property_id", sa.Text(), primary_key=True),
        sa.Column("report_def_id", sa.Text(), primary_key=True),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("definition_json", sa.Text(), nullable=False),
        sa.Column("scheduled", sa.Integer(), nullable=False),
        sa.Column("created_by", sa.Text(), nullable=True),
        sa.Column("created_at", sa.Text(), nullable=False),
        sa.Column("updated_at", sa.Text(), nullable=False),
        sa.CheckConstraint("kind IN ('report', 'funnel')", name="ck_ga4_saved_reports_kind"),
        sa.CheckConstraint("scheduled IN (0, 1)", name="ck_ga4_saved_reports_scheduled_bool"),
    )
    op.create_table(
        "ga4_tool_usage",
        sa.Column("usage_id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("property_id", sa.Text(), nullable=False),
        sa.Column("used_at", sa.Text(), nullable=False),
        sa.Column("tokens", sa.Integer(), nullable=False),
        sa.CheckConstraint("tokens >= 0", name="ck_ga4_tool_usage_tokens"),
    )
    op.create_index("ix_ga4_tool_usage_property", "ga4_tool_usage", ["property_id", "used_at"])


def downgrade() -> None:
    """Migrations are forward-only (T-05)."""
    raise NotImplementedError("state migrations are forward-only")
