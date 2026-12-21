# SPDX-License-Identifier: AGPL-3.0-only

"""Whether a human link was sent by URL elicitation (P16.26).

``human_links.elicited``: 1 when the link was asked through the client's URL elicitation, 0 when it was
printed as an ordinary result (P16.10). A client without URL mode finds an earlier link by its binding and
reports its outcome; an unused link that only an elicitation carried may never have been shown (the client
closed), so that client prints a link of its own instead of reporting ``pending`` with no link. Links made
before this revision are 0, the earlier behaviour (they expire within an hour).

Revision ID: 0040
Revises: 0039
"""

import sqlalchemy as sa
from alembic import op

revision = "0040"
down_revision = "0039"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "human_links", sa.Column("elicited", sa.Integer(), nullable=False, server_default=sa.text("0"))
    )


def downgrade() -> None:
    """Migrations are forward-only (T-05)."""
    raise NotImplementedError("state migrations are forward-only")
