# SPDX-License-Identifier: AGPL-3.0-only

"""Approvals and dispatch intents of write actions (P9.03, U-02, S-05).

``action_approvals`` holds one HMAC-signed, single-use approval per action, bound to the action's payload
digest; only ``consumed_at`` is ever set, once. ``action_dispatches`` is the durable dispatch intent written
before the platform API is called; while ``released_at`` is NULL it is the entity's lock (a partial unique
index allows one unreleased dispatch per entity). Neither table can lose a row.

Revision ID: 0016
Revises: 0015
"""

import sqlalchemy as sa
from alembic import op

revision = "0016"
down_revision = "0015"
branch_labels = None
depends_on = None

APPROVAL_FIXED = (
    "approval_id",
    "action_id",
    "payload_digest",
    "session_id",
    "approved_at",
    "reauthenticated",
)
DISPATCH_FIXED = (
    "action_id",
    "approval_id",
    "source",
    "connection_id",
    "entity",
    "idempotency_key",
    "intent_at",
)


def _changed(columns: tuple[str, ...]) -> str:
    return " OR ".join(f"NEW.{c} IS NOT OLD.{c}" for c in columns)


TRIGGERS = (
    """CREATE TRIGGER tr_action_approvals_no_delete BEFORE DELETE ON action_approvals
    BEGIN SELECT RAISE(ABORT, 'approvals are an immutable record'); END""",
    f"""CREATE TRIGGER tr_action_approvals_fixed BEFORE UPDATE ON action_approvals
    WHEN OLD.consumed_at IS NOT NULL OR NEW.consumed_at IS NULL OR NEW.signature IS NOT OLD.signature
      OR {_changed(APPROVAL_FIXED)}
    BEGIN SELECT RAISE(ABORT, 'an approval is only consumed, once'); END""",
    """CREATE TRIGGER tr_action_dispatches_no_delete BEFORE DELETE ON action_dispatches
    BEGIN SELECT RAISE(ABORT, 'dispatch intents are an immutable record'); END""",
    f"""CREATE TRIGGER tr_action_dispatches_fixed BEFORE UPDATE ON action_dispatches
    WHEN OLD.released_at IS NOT NULL OR NEW.released_at IS NULL OR {_changed(DISPATCH_FIXED)}
    BEGIN SELECT RAISE(ABORT, 'a dispatch intent is only released, once'); END""",
)


def upgrade() -> None:
    op.create_table(
        "action_approvals",
        sa.Column("approval_id", sa.Text(), primary_key=True),
        sa.Column(
            "action_id",
            sa.Text(),
            sa.ForeignKey("proposal_actions.action_id", ondelete="RESTRICT"),
            nullable=False,
            unique=True,
        ),
        sa.Column("payload_digest", sa.Text(), nullable=False),
        sa.Column("session_id", sa.Text(), nullable=False),
        sa.Column("approved_at", sa.Text(), nullable=False),
        sa.Column("reauthenticated", sa.Integer(), nullable=False),
        sa.Column("signature", sa.Text(), nullable=False),
        sa.Column("consumed_at", sa.Text()),
    )
    op.create_table(
        "action_dispatches",
        sa.Column(
            "action_id",
            sa.Text(),
            sa.ForeignKey("proposal_actions.action_id", ondelete="RESTRICT"),
            primary_key=True,
        ),
        sa.Column(
            "approval_id",
            sa.Text(),
            sa.ForeignKey("action_approvals.approval_id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("source", sa.Text(), nullable=False),
        sa.Column("connection_id", sa.Text(), nullable=False),
        sa.Column("entity", sa.Text(), nullable=False),
        sa.Column("idempotency_key", sa.Text(), nullable=False),
        sa.Column("intent_at", sa.Text(), nullable=False),
        sa.Column("released_at", sa.Text()),
        sa.Column("outcome", sa.Text()),
    )
    op.create_index(
        "ux_action_dispatches_entity_lock",
        "action_dispatches",
        ["source", "connection_id", "entity"],
        unique=True,
        sqlite_where=sa.text("released_at IS NULL"),
    )
    for trigger in TRIGGERS:
        op.execute(trigger)


def downgrade() -> None:
    """Migrations are forward-only (T-05)."""
    raise NotImplementedError("state migrations are forward-only")
