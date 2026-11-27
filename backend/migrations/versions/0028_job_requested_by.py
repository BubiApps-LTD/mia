# SPDX-License-Identifier: AGPL-3.0-only

"""Who requested a manual job (P11.46).

``jobs.requested_by``: nullable text recording ``panel``, ``mcp:<token_id>`` or ``oauth:<client>`` on
manually requested jobs (``NULL`` for scheduled, backfill, gap-fill and maintenance jobs).

Revision ID: 0028
Revises: 0027
"""

import sqlalchemy as sa
from alembic import op

revision = "0028"
down_revision = "0027"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("jobs", sa.Column("requested_by", sa.Text(), nullable=True))


def downgrade() -> None:
    """Migrations are forward-only (T-05)."""
    raise NotImplementedError("state migrations are forward-only")
