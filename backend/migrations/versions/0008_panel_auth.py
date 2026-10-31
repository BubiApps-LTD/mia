# SPDX-License-Identifier: AGPL-3.0-only

"""Panel auth: the single admin (argon2id hash, optional TOTP) and server-side sessions (P2.02, S-06).

Revision ID: 0008
Revises: 0007
"""

import sqlalchemy as sa
from alembic import op

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "panel_admin",
        sa.Column("admin_id", sa.Integer(), primary_key=True),
        sa.Column("password_hash", sa.Text(), nullable=False),
        sa.Column("totp_enabled", sa.Integer(), nullable=False),
        sa.Column("totp_last_step", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.Text(), nullable=False),
        sa.Column("updated_at", sa.Text(), nullable=False),
        sa.CheckConstraint("admin_id = 1", name="ck_panel_admin_single"),
        sa.CheckConstraint("totp_enabled IN (0, 1)", name="ck_panel_admin_totp_bool"),
    )
    op.create_table(
        "panel_sessions",
        sa.Column("session_id", sa.Text(), primary_key=True),
        sa.Column("token_hash", sa.Text(), nullable=False),
        sa.Column("created_at", sa.Text(), nullable=False),
        sa.Column("last_seen_at", sa.Text(), nullable=False),
        sa.Column("expires_at", sa.Text(), nullable=False),
        sa.Column("revoked_at", sa.Text(), nullable=True),
        sa.Column("user_agent", sa.Text(), nullable=True),
    )
    op.create_index("ux_panel_sessions_token_hash", "panel_sessions", ["token_hash"], unique=True)


def downgrade() -> None:
    """Migrations are forward-only (T-05)."""
    raise NotImplementedError("state migrations are forward-only")
