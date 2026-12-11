# SPDX-License-Identifier: AGPL-3.0-only

"""Single-use links MIA sends a human (P16.08).

``human_links``: one row per link for credential entry, OAuth sign-in, admin setup, token reveal, action
review and irreversible-operation confirm. ``link_hash`` is the hex SHA-256 of the random 256-bit clear ID;
the clear ID is never stored (U-08). ``used_at`` is set once, by a compare-and-set; ``outcome`` is what the
agent may learn about the human's step, and ``outcome_reason`` is redacted. A vault record sealed for a link
is ``human_link.<link_hash>`` and is deleted when the expired link is swept (S-01).

Revision ID: 0034
Revises: 0033
"""

import sqlalchemy as sa
from alembic import op

revision = "0034"
down_revision = "0033"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "human_links",
        sa.Column("link_hash", sa.Text(), primary_key=True),
        sa.Column("purpose", sa.Text(), nullable=False),
        sa.Column("subject", sa.Text(), nullable=True),
        sa.Column("payload_digest", sa.Text(), nullable=True),
        sa.Column("principal", sa.Text(), nullable=False),
        sa.Column("project_id", sa.Text(), nullable=True),
        sa.Column("created_at", sa.Text(), nullable=False),
        sa.Column("expires_at", sa.Text(), nullable=False),
        sa.Column("used_at", sa.Text(), nullable=True),
        sa.Column("outcome", sa.Text(), nullable=False, server_default=sa.text("'pending'")),
        sa.Column("outcome_reason", sa.Text(), nullable=True),
        sa.CheckConstraint(
            "purpose IN ('credential', 'oauth', 'admin_setup', 'token_reveal', 'review', 'confirm')",
            name="ck_human_links_purpose",
        ),
        sa.CheckConstraint(
            "outcome IN ('pending', 'saved_and_tested', 'saved_test_failed', 'approved_and_applied', "
            "'rejected', 'failed', 'done', 'expired')",
            name="ck_human_links_outcome",
        ),
    )
    op.create_index("ix_human_links_expires_at", "human_links", ["expires_at"])


def downgrade() -> None:
    """Migrations are forward-only (T-05)."""
    raise NotImplementedError("state migrations are forward-only")
