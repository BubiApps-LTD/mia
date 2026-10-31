# SPDX-License-Identifier: AGPL-3.0-only

"""MCP bearer tokens: hash-only storage, scopes and project restriction (P3.02, S-03).

Revision ID: 0005
Revises: 0004
"""

import sqlalchemy as sa
from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "mcp_tokens",
        sa.Column("token_id", sa.Text(), primary_key=True),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("token_hash", sa.Text(), nullable=False),
        sa.Column("scopes", sa.Text(), nullable=False),
        sa.Column("all_projects", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.Text(), nullable=False),
        sa.Column("revoked_at", sa.Text(), nullable=True),
        sa.CheckConstraint("all_projects IN (0, 1)", name="ck_mcp_tokens_all_projects_bool"),
    )
    op.create_index("ux_mcp_tokens_token_hash", "mcp_tokens", ["token_hash"], unique=True)
    op.create_table(
        "mcp_token_projects",
        sa.Column(
            "token_id",
            sa.Text(),
            sa.ForeignKey("mcp_tokens.token_id", ondelete="RESTRICT"),
            primary_key=True,
        ),
        sa.Column(
            "project_id",
            sa.Text(),
            sa.ForeignKey("projects.project_id", ondelete="RESTRICT"),
            primary_key=True,
        ),
    )


def downgrade() -> None:
    """Migrations are forward-only (T-05)."""
    raise NotImplementedError("state migrations are forward-only")
