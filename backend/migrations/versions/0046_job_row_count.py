# SPDX-License-Identifier: AGPL-3.0-only

"""The rows of the pull a job wrote (P24.18).

``jobs.row_count``: for a pull, backfill or gap-fill job that recorded at least one lake pull, the rows
those pull records hold, as the source returned them (``PullRecord.rows``, the count ``meta.pulls.row_count``
serves; nothing computed, U-01). The pull runner sets it when the pull ends. NULL for a job that recorded no
pull, for every other kind and for every job written before this revision.

Revision ID: 0046
Revises: 0045
"""

import sqlalchemy as sa
from alembic import op

revision = "0046"
down_revision = "0045"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("jobs", sa.Column("row_count", sa.Integer(), nullable=True))


def downgrade() -> None:
    """Migrations are forward-only (T-05)."""
    raise NotImplementedError("state migrations are forward-only")
