# SPDX-License-Identifier: AGPL-3.0-only

"""Names the source reported for the parts a connection's discovery found (P13.26).

Revision ID: 0020
Revises: 0019
"""

import sqlalchemy as sa
from alembic import op

revision = "0020"
down_revision = "0019"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "part_names",
        sa.Column(
            "connection_id",
            sa.Text(),
            sa.ForeignKey("connections.connection_id", ondelete="RESTRICT"),
            primary_key=True,
        ),
        sa.Column("selector_type", sa.Text(), primary_key=True),
        sa.Column("selector_value", sa.Text(), primary_key=True),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("detail", sa.Text(), nullable=True),
        sa.Column("updated_at", sa.Text(), nullable=False),
    )


def downgrade() -> None:
    """Migrations are forward-only (T-05)."""
    raise NotImplementedError("state migrations are forward-only")
