# SPDX-License-Identifier: AGPL-3.0-only

"""Error kinds on jobs and "Needs attention" holds on streams (P11.39).

``jobs.error_kind``: the kind of a job's permanent error (``permission``, ``config_unbound``, ``egress``,
``request_rejected``, ``auth``, ``transient_exhausted``, ``unknown_stream``); NULL for a job without one.

``connection_streams.hold_kind``, ``hold_reason``, ``held_at``, ``hold_basis``: a permanent error holds
only the affected stream. ``hold_basis`` (JSON) records what the hold was decided against (the credential,
the binding set, the stream setting, the MIA version); a change releases it. NULL = not held; a stream
without a settings row gets one (switched on, declared schedule) when it is held.

Revision ID: 0025
Revises: 0024
"""

import sqlalchemy as sa
from alembic import op

revision = "0025"
down_revision = "0024"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("jobs", sa.Column("error_kind", sa.Text(), nullable=True))
    for name in ("hold_kind", "hold_reason", "held_at", "hold_basis"):
        op.add_column("connection_streams", sa.Column(name, sa.Text(), nullable=True))


def downgrade() -> None:
    """Migrations are forward-only (T-05)."""
    raise NotImplementedError("state migrations are forward-only")
