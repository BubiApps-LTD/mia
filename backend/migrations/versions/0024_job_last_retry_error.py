# SPDX-License-Identifier: AGPL-3.0-only

"""A job keeps the reason of its last retry (P11.38).

``jobs.last_retry_error``: the redacted reason of the job's last trip back to the queue (a transient
failure or a wait). ``error`` is cleared when the job ends ``done``; this column is not, so a job that
failed once and then succeeded still says why it had to retry. NULL for a job that never retried.

Revision ID: 0024
Revises: 0023
"""

import sqlalchemy as sa
from alembic import op

revision = "0024"
down_revision = "0023"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("jobs", sa.Column("last_retry_error", sa.Text(), nullable=True))


def downgrade() -> None:
    """Migrations are forward-only (T-05)."""
    raise NotImplementedError("state migrations are forward-only")
