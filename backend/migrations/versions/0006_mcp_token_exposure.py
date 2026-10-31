# SPDX-License-Identifier: AGPL-3.0-only

"""MCP token table allowlist and the user-level tables switch (P3.09, S-10).

Revision ID: 0006
Revises: 0005
"""

import sqlalchemy as sa
from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # NULL = every table; otherwise a JSON list of logical relations (``core.ad_campaigns``).
    op.add_column("mcp_tokens", sa.Column("tables", sa.Text(), nullable=True))
    # 1 = user-level tables readable (the default for existing tokens), 0 = refused for this token.
    op.add_column(
        "mcp_tokens",
        sa.Column("user_level_tables", sa.Integer(), nullable=False, server_default=sa.text("1")),
    )


def downgrade() -> None:
    """Migrations are forward-only (T-05)."""
    raise NotImplementedError("state migrations are forward-only")
