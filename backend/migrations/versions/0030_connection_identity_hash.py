# SPDX-License-Identifier: AGPL-3.0-only

"""The duplicate connection guard's identity fingerprint (P11.49).

``connections.identity_hash``: nullable text, a salted SHA-256 of the credential's identity (service-account
``client_email`` or OAuth subject plus the visible account or property ids; ``mia.state.identity``). It is
computed when a key passes "Test and save" or a connection test, never from a decrypted vault record, and
never holds the identity in clear text (U-08). Existing connections stay NULL until their next passed test
and never match until then.

Revision ID: 0030
Revises: 0029
"""

import sqlalchemy as sa
from alembic import op

revision = "0030"
down_revision = "0029"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("connections", sa.Column("identity_hash", sa.Text(), nullable=True))


def downgrade() -> None:
    """Migrations are forward-only (T-05)."""
    raise NotImplementedError("state migrations are forward-only")
