# SPDX-License-Identifier: AGPL-3.0-only

"""Reject reason codes (P24.12).

``action_events.reason_code``: the code the human picked when rejecting an action in the panel, one of
``too_large``, ``wrong_target``, ``stale_data``, ``not_now``, ``other`` (``catalog.REJECT_CODES``);
the free text stays in ``detail``. NULL for every other event and for a rejection made before this revision.
``memory_proposals.decision_code``: the same code for a held memory write the human rejected; NULL otherwise.
Both are nullable so older rows read ``null``.

Revision ID: 0043
Revises: 0042
"""

import sqlalchemy as sa
from alembic import op

revision = "0043"
down_revision = "0042"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("action_events", sa.Column("reason_code", sa.Text(), nullable=True))
    op.add_column("memory_proposals", sa.Column("decision_code", sa.Text(), nullable=True))


def downgrade() -> None:
    """Migrations are forward-only (T-05)."""
    raise NotImplementedError("state migrations are forward-only")
