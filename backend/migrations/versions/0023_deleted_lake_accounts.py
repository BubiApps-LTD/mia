# SPDX-License-Identifier: AGPL-3.0-only

"""A deleted project's own data leaves the warehouse; its raw lake files stay (KARAR review r1, KR9, U-04).

- ``connection_lake_accounts``: the lake accounts (source, ``account_id``) each connection's pulls wrote,
  recorded by the app's pull handler (``mia.connectors.pulls``).
- ``deleted_lake_accounts``: the accounts of a deleted project's own connections (recorded, or named by
  their bound parts) that no remaining connection pulls or binds, with the moment of the deletion. Every
  warehouse build leaves the pulls of these accounts made up to that moment out of the ``raw`` views and
  ``meta.pulls`` (``mia.warehouse.raw.attach_lake``), so a rebuild from raw yields the same result; a pull
  made later (the account connected again) is published as usual.

Revision ID: 0023
Revises: 0022
"""

import sqlalchemy as sa
from alembic import op

revision = "0023"
down_revision = "0022"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "connection_lake_accounts",
        sa.Column("connection_id", sa.Text(), primary_key=True),
        sa.Column("source", sa.Text(), primary_key=True),
        sa.Column("account_id", sa.Text(), primary_key=True),
    )
    op.create_table(
        "deleted_lake_accounts",
        sa.Column("source", sa.Text(), primary_key=True),
        sa.Column("account_id", sa.Text(), primary_key=True),
        sa.Column("deleted_at", sa.Text(), primary_key=True),
    )


def downgrade() -> None:
    """Migrations are forward-only (T-05)."""
    raise NotImplementedError("state migrations are forward-only")
