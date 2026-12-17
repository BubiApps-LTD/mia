# SPDX-License-Identifier: AGPL-3.0-only

"""When a job's credential error was first followed by a passed connection test (P15.31).

``jobs.credential_checked_at``: nullable ISO 8601 UTC text, set once on a failed job with an ``auth`` or
``permission`` error when the next connection test passes, and never moved by a later test.
``connections.credential_checked_at`` (revision 0033) keeps only the newest passed test, so a second test
re-dated errors an earlier one had resolved. The errors finished before the newest recorded test get its
time here, the only one known.

Revision ID: 0037
Revises: 0036
"""

import sqlalchemy as sa
from alembic import op

revision = "0037"
down_revision = "0036"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("jobs", sa.Column("credential_checked_at", sa.Text(), nullable=True))
    # credential_checked_at is YYYY-MM-DDTHH:MM:SSZ, finished_at has microseconds: compare in the latter form
    op.execute(
        "UPDATE jobs SET credential_checked_at = c.credential_checked_at FROM connections AS c"
        " WHERE c.connection_id = jobs.source_id AND c.credential_checked_at IS NOT NULL"
        " AND jobs.status = 'failed' AND jobs.error_kind IN ('auth', 'permission')"
        " AND jobs.finished_at < replace(c.credential_checked_at, 'Z', '.000000Z')"
    )


def downgrade() -> None:
    """Migrations are forward-only (T-05)."""
    raise NotImplementedError("state migrations are forward-only")
