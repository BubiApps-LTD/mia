# SPDX-License-Identifier: AGPL-3.0-only

"""The runlog entries a held memory append rotated out (P19 review r2).

``memory_proposals.rotated``: nullable JSON list of the runlog entry lines a held ``memory_log`` append
rotated out of the active runlog when it was held. The approval (as held, or edited by the owner) moves
exactly these entries to their month pages, as the append would have; a held regular update of the runlog
stores none, so its approval archives nothing. NULL (every other proposal, and every proposal held before
this revision) is an empty list.

Revision ID: 0039
Revises: 0038
"""

import sqlalchemy as sa
from alembic import op

revision = "0039"
down_revision = "0038"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("memory_proposals", sa.Column("rotated", sa.Text(), nullable=True))


def downgrade() -> None:
    """Migrations are forward-only (T-05)."""
    raise NotImplementedError("state migrations are forward-only")
