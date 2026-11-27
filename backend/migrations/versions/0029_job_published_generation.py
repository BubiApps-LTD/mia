# SPDX-License-Identifier: AGPL-3.0-only

"""The generation that made a finished job's data visible (P11.47).

``jobs.published_generation``: nullable integer. The warehouse publisher (P11.33) sets it, after a
successful publish, on every ``done`` pull, backfill and gap-fill job that finished before that publish's
build started. ``sync_status`` reports a job as ``visible`` when it is set and not newer than the current
generation.

Existing ``done`` jobs that finished before the current generation was published get that generation, so
jobs finished long ago do not read "pending publish" on a lake that is not dirty; the rest are set by the
next publish.

Revision ID: 0029
Revises: 0028
"""

from datetime import UTC, datetime

import sqlalchemy as sa
from alembic import op

revision = "0029"
down_revision = "0028"
branch_labels = None
depends_on = None

_FORMAT = "%Y-%m-%dT%H:%M:%S.%fZ"  # mia.scheduler.model.to_text and mia.state.generations


def upgrade() -> None:
    op.add_column("jobs", sa.Column("published_generation", sa.Integer(), nullable=True))
    bind = op.get_bind()
    current = bind.execute(
        sa.text(
            "SELECT g.n, g.published_at FROM current_generation c "
            "JOIN generations g ON g.n = c.n WHERE c.id = 1"
        )
    ).first()
    if current is None:
        return
    try:
        cut = datetime.strptime(str(current.published_at), _FORMAT).replace(tzinfo=UTC).strftime(_FORMAT)
    except ValueError:
        return
    bind.execute(
        sa.text(
            "UPDATE jobs SET published_generation = :n WHERE status = 'done' "
            "AND kind IN ('pull', 'backfill', 'gap_fill') AND finished_at IS NOT NULL AND finished_at < :cut"
        ),
        {"n": int(current.n), "cut": cut},
    )


def downgrade() -> None:
    """Migrations are forward-only (T-05)."""
    raise NotImplementedError("state migrations are forward-only")
