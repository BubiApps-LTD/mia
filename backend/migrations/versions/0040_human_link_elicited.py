# SPDX-License-Identifier: AGPL-3.0-only

"""Whether a human link was sent by URL elicitation (P16.26).

``human_links.elicited``: 1 when the link was asked through the client's URL elicitation, 0 when it was
printed as an ordinary result (P16.10). A client without URL mode finds an earlier link by its binding and
reports its outcome; an unused link that only an elicitation carried may never have been shown (the client
closed), so that client prints a link of its own instead of reporting ``pending`` with no link.

Revision 0039 did not record how a link was sent, so an unused ``pending`` link it left is set to 1 (P16.28):
it may have gone by URL elicitation to a client that closed, and a client without URL mode then prints a fresh
link instead of waiting for ``new_link`` or the expiry. A printed one is only replaced by a new link (both
stay single-use and expire on their own). A used link keeps 0: its outcome is the step's and is reported.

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
    op.execute("UPDATE human_links SET elicited = 1 WHERE used_at IS NULL AND outcome = 'pending'")


def downgrade() -> None:
    """Migrations are forward-only (T-05)."""
    raise NotImplementedError("state migrations are forward-only")
