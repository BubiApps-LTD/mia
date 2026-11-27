# SPDX-License-Identifier: AGPL-3.0-only

"""A connection-level "Sync every" (P11.45, ADR-0038).

``connections.sync_every_seconds``: how often the connection's streams are pulled (1 to 24 hours); NULL
means the default of 3 hours. Existing connections keep NULL, so they follow the default.

Revision ID: 0026
Revises: 0025
"""

import sqlalchemy as sa
from alembic import op

revision = "0026"
down_revision = "0025"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("connections", sa.Column("sync_every_seconds", sa.Integer(), nullable=True))


def downgrade() -> None:
    """Migrations are forward-only (T-05)."""
    raise NotImplementedError("state migrations are forward-only")
