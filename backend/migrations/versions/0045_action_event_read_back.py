# SPDX-License-Identifier: AGPL-3.0-only

"""The values MIA read back for a sent change (P24.28).

``action_events.read_back``: on an event the engine wrote after reading the entity back (an executor
result, a reconciliation or a manual verification), canonical JSON
``{"read_at": ISO UTC, "fields": [{"field", "expected", "live", "held"}]}`` with one entry per field of the
action's ``after``: the value sent, the source-reported live value and the engine's own equality check
(nothing computed, U-01). NULL for every other event and for every event written before this revision.

Revision ID: 0045
Revises: 0044
"""

import sqlalchemy as sa
from alembic import op

revision = "0045"
down_revision = "0044"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("action_events", sa.Column("read_back", sa.Text(), nullable=True))


def downgrade() -> None:
    """Migrations are forward-only (T-05)."""
    raise NotImplementedError("state migrations are forward-only")
