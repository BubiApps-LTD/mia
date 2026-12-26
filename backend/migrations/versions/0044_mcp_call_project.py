# SPDX-License-Identifier: AGPL-3.0-only

"""The project of an audited MCP call (P24.03, ux-audit X-23).

``mcp_calls.project_id``: the call's ``project`` argument once validated (an existing project the token may
read; ``mia.mcp.audit.AuditLog.record``), so the Activity stream and ``activity_list`` can keep a token
restricted to projects inside them (U-09). NULL for a call without a project, for ``portfolio`` and for every
call recorded before this revision ("project unknown": only a caller allowed every project sees those rows).

Revision ID: 0044
Revises: 0043
"""

import sqlalchemy as sa
from alembic import op

revision = "0044"
down_revision = "0043"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("mcp_calls", sa.Column("project_id", sa.Text(), nullable=True))


def downgrade() -> None:
    """Migrations are forward-only (T-05)."""
    raise NotImplementedError("state migrations are forward-only")
