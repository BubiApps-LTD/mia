# SPDX-License-Identifier: AGPL-3.0-only

"""OAuth 2.1 client registration: pre-registered and dynamically registered clients (P10.02, S-03).

A Client ID Metadata Document client (an https ``client_id``) is not stored: its document is fetched through
the restricted fetcher. ``oauth_clients`` holds the clients the owner registered in the panel (``registered``)
and, when the opt-in RFC 7591 endpoint is on, the ones that registered themselves (``dynamic``). Only the
SHA-256 of a client secret is stored (U-08); a revoked client never authorizes again.

Revision ID: 0018
Revises: 0017
"""

import sqlalchemy as sa
from alembic import op

revision = "0018"
down_revision = "0017"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "oauth_clients",
        sa.Column("client_id", sa.Text(), primary_key=True),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("redirect_uris", sa.Text(), nullable=False),
        sa.Column("secret_hash", sa.Text(), nullable=True),
        sa.Column("created_at", sa.Text(), nullable=False),
        sa.Column("revoked_at", sa.Text(), nullable=True),
        sa.CheckConstraint("kind IN ('registered', 'dynamic')", name="ck_oauth_clients_kind"),
    )


def downgrade() -> None:
    """Migrations are forward-only (T-05)."""
    raise NotImplementedError("state migrations are forward-only")
