# SPDX-License-Identifier: AGPL-3.0-only

"""Which step a replacement human link stands in for (P16 review r1).

``human_links.replaces``: the ``link_hash`` of the first link of the step a printed replacement link was made
for (P16.29: a client without URL mode gets a fresh link when the last one was sent by URL elicitation and is
still unused). NULL for a link that replaces none. Using one link of a token reveal ends only the other unused
links of its own step, never an independent request that happens to carry the same arguments. Links made
before this revision replace none.

Revision ID: 0042
Revises: 0041
"""

import sqlalchemy as sa
from alembic import op

revision = "0042"
down_revision = "0041"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("human_links", sa.Column("replaces", sa.Text(), nullable=True))


def downgrade() -> None:
    """Migrations are forward-only (T-05)."""
    raise NotImplementedError("state migrations are forward-only")
