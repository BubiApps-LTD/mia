# SPDX-License-Identifier: AGPL-3.0-only

"""MCP token expiry, kind and setup principal (P21.03, ADR-0058).

- ``mcp_tokens.expires_at``: ISO 8601 UTC; NULL = never (every token made before this revision).
  Verification refuses a token at or after it, so ``/mcp`` answers 401 and a client re-runs its helper.
- ``mcp_tokens.kind``: ``token`` (panel, CLI, reveal page) or ``helper`` (minted by ``mia agent-header``).
- ``mcp_tokens.setup_principal``: 1 for a helper token minted while setup is open; it authenticates as the
  setup principal of P16.14 and dies with setup completion as well.

Revision ID: 0041
Revises: 0040
"""

import sqlalchemy as sa
from alembic import op

revision = "0041"
down_revision = "0040"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("mcp_tokens", sa.Column("expires_at", sa.Text(), nullable=True))
    op.add_column(
        "mcp_tokens", sa.Column("kind", sa.Text(), nullable=False, server_default=sa.text("'token'"))
    )
    op.add_column(
        "mcp_tokens",
        sa.Column("setup_principal", sa.Integer(), nullable=False, server_default=sa.text("0")),
    )


def downgrade() -> None:
    """Migrations are forward-only (T-05)."""
    raise NotImplementedError("state migrations are forward-only")
