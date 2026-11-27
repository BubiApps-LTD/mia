# SPDX-License-Identifier: AGPL-3.0-only

"""The history import controls of a connection (P11.55).

``connections.history_paused``: 1 while the owner paused the history import; the dispatcher then leaves the
connection's backfill jobs queued. ``connections.history_depth_days``: how many days of history the import
reaches back (at most the connector's declared depth); NULL means the declared depth. Existing connections
keep the import running at the declared depth.

Revision ID: 0027
Revises: 0026
"""

import sqlalchemy as sa
from alembic import op

revision = "0027"
down_revision = "0026"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "connections",
        sa.Column("history_paused", sa.Integer(), nullable=False, server_default=sa.text("0")),
    )
    op.add_column("connections", sa.Column("history_depth_days", sa.Integer(), nullable=True))


def downgrade() -> None:
    """Migrations are forward-only (T-05)."""
    raise NotImplementedError("state migrations are forward-only")
