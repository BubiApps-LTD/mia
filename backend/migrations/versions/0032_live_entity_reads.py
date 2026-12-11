# SPDX-License-Identifier: AGPL-3.0-only

"""live_entity_get records every live read it served (P9.18).

``live_entity_reads``: one row per read of one campaign, ad set / ad group, ad or keyword from the ad
platform's API, after the entity's campaign was checked to belong to the project (U-09). ``fields`` is the
JSON of the values the platform returned. The writer copies the rows into ``hist.live_entity_reads`` on every
warehouse run (``mia.warehouse.live_reads``). No token, credential or agent text is kept (U-08).

Revision ID: 0032
Revises: 0031
"""

import sqlalchemy as sa
from alembic import op

revision = "0032"
down_revision = "0031"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "live_entity_reads",
        sa.Column("read_id", sa.Text(), primary_key=True),
        sa.Column("project_id", sa.Text(), nullable=False),
        sa.Column("connection_id", sa.Text(), nullable=False),
        sa.Column("source", sa.Text(), nullable=False),
        sa.Column("entity_kind", sa.Text(), nullable=False),
        sa.Column("entity_id", sa.Text(), nullable=False),
        sa.Column("campaign_id", sa.Text(), nullable=False),
        sa.Column("fields", sa.Text(), nullable=False),
        sa.Column("read_at", sa.Text(), nullable=False),
    )
    op.create_index("ix_live_entity_reads_project_id", "live_entity_reads", ["project_id", "read_at"])


def downgrade() -> None:
    """Migrations are forward-only (T-05)."""
    raise NotImplementedError("state migrations are forward-only")
