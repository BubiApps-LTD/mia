# SPDX-License-Identifier: AGPL-3.0-only

"""source_query_ga4 records every definition it ran, saved or not (P14.24).

``ga4_saved_reports.saved``: 1 = the project saved the definition (``save``/``schedule``/a rerun by id), 0 =
an agent only ran it. Every row before this revision was saved, so the column defaults to 1. The listing of
the tool and ``core.ga4_agent_report_defs`` show both kinds; only saved rows rerun by id or go on the
schedule. The answered ranges are not stored here: they are the lake's own pull records of each definition.

Revision ID: 0031
Revises: 0030
"""

import sqlalchemy as sa
from alembic import op

revision = "0031"
down_revision = "0030"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "ga4_saved_reports", sa.Column("saved", sa.Integer(), nullable=False, server_default=sa.text("1"))
    )


def downgrade() -> None:
    """Migrations are forward-only (T-05)."""
    raise NotImplementedError("state migrations are forward-only")
