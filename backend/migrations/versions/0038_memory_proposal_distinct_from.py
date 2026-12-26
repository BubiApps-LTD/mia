# SPDX-License-Identifier: AGPL-3.0-only

"""The ``distinct_from`` of a held memory create (P19 review r1).

``memory_proposals.distinct_from``: nullable JSON list of the note slugs the agent named as different
from the new note, with its reason (``memory_write``'s ``distinct_from``). The approval applies the held
create with the same exception the write passed with, so a near-duplicate the agent explained is not
refused at approval. NULL (every proposal held before this revision) is an empty list.

Revision ID: 0038
Revises: 0037
"""

import sqlalchemy as sa
from alembic import op

revision = "0038"
down_revision = "0037"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("memory_proposals", sa.Column("distinct_from", sa.Text(), nullable=True))


def downgrade() -> None:
    """Migrations are forward-only (T-05)."""
    raise NotImplementedError("state migrations are forward-only")
