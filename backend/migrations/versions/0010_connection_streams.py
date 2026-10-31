# SPDX-License-Identifier: AGPL-3.0-only

"""Per-connection stream settings: on/off and a schedule override (P2.05).

Revision ID: 0010
Revises: 0009
"""

import sqlalchemy as sa
from alembic import op

revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "connection_streams",
        sa.Column(
            "connection_id",
            sa.Text(),
            sa.ForeignKey("connections.connection_id", ondelete="RESTRICT"),
            primary_key=True,
        ),
        sa.Column("stream", sa.Text(), primary_key=True),
        sa.Column("enabled", sa.Integer(), nullable=False),
        sa.Column("every_seconds", sa.Integer(), nullable=True),
        sa.Column("updated_at", sa.Text(), nullable=False),
        sa.CheckConstraint("enabled IN (0, 1)", name="ck_connection_streams_enabled_bool"),
        sa.CheckConstraint(
            "every_seconds IS NULL OR every_seconds > 0", name="ck_connection_streams_every_positive"
        ),
    )


def downgrade() -> None:
    """Migrations are forward-only (T-05)."""
    raise NotImplementedError("state migrations are forward-only")
