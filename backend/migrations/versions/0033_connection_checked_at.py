# SPDX-License-Identifier: AGPL-3.0-only

"""When a connection's credential last passed a connection test (P15.05).

``connections.credential_checked_at``: nullable ISO 8601 UTC text, set when the panel's Test (or "Test and
save", or a discovery) passes and when the periodic re-test of an ``auth_error`` connection passes (P15.03).
The connection page reads it to mark a credential error resolved. Existing connections stay NULL until their
next passed test. No credential or token is kept (U-08).

Revision ID: 0033
Revises: 0032
"""

import sqlalchemy as sa
from alembic import op

revision = "0033"
down_revision = "0032"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("connections", sa.Column("credential_checked_at", sa.Text(), nullable=True))


def downgrade() -> None:
    """Migrations are forward-only (T-05)."""
    raise NotImplementedError("state migrations are forward-only")
