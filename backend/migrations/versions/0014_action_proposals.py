# SPDX-License-Identifier: AGPL-3.0-only

"""Write proposals, their actions and the append-only action audit log (P9.01, U-02, S-05).

Revision ID: 0014
Revises: 0013
"""

import sqlalchemy as sa
from alembic import op

revision = "0014"
down_revision = "0013"
branch_labels = None
depends_on = None

STATUSES = (
    "'pending_approval', 'approved', 'dispatching', 'applied', 'failed', 'partially_applied', 'unknown', "
    "'reconciled_applied', 'reconciled_failed', 'reconciled_partially_applied', 'stale', 'expired', "
    "'rejected', 'cancelled', 'manual_required'"
)
PAYLOAD = ("params", "before_state", "after_state", "inverse", "payload_digest", "entity", "connection_id")

TRIGGERS = (
    """CREATE TRIGGER tr_action_proposals_no_delete BEFORE DELETE ON action_proposals
    BEGIN SELECT RAISE(ABORT, 'proposals are an immutable record'); END""",
    """CREATE TRIGGER tr_proposal_actions_no_delete BEFORE DELETE ON proposal_actions
    BEGIN SELECT RAISE(ABORT, 'proposal actions are an immutable record'); END""",
    f"""CREATE TRIGGER tr_proposal_actions_payload_fixed BEFORE UPDATE OF {", ".join(PAYLOAD)}
    ON proposal_actions
    BEGIN SELECT RAISE(ABORT, 'the payload of a proposed action never changes'); END""",
    """CREATE TRIGGER tr_action_events_no_update BEFORE UPDATE ON action_events
    BEGIN SELECT RAISE(ABORT, 'the action audit log is append-only'); END""",
    """CREATE TRIGGER tr_action_events_no_delete BEFORE DELETE ON action_events
    BEGIN SELECT RAISE(ABORT, 'the action audit log is append-only'); END""",
)


def upgrade() -> None:
    op.create_table(
        "action_proposals",
        sa.Column("proposal_id", sa.Text(), primary_key=True),
        sa.Column(
            "project_id",
            sa.Text(),
            sa.ForeignKey("projects.project_id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("token_id", sa.Text(), nullable=False),
        sa.Column("idempotency_key", sa.Text()),
        sa.Column("rationale", sa.Text(), nullable=False),
        sa.Column("evidence", sa.Text(), nullable=False),
        sa.Column("created_at", sa.Text(), nullable=False),
        sa.Column("expires_at", sa.Text(), nullable=False),
    )
    op.create_index("ix_action_proposals_project_id", "action_proposals", ["project_id", "created_at"])
    op.create_index(
        "ux_action_proposals_idempotency",
        "action_proposals",
        ["token_id", "project_id", "idempotency_key"],
        unique=True,
        sqlite_where=sa.text("idempotency_key IS NOT NULL"),
    )
    op.create_table(
        "proposal_actions",
        sa.Column("action_id", sa.Text(), primary_key=True),
        sa.Column(
            "proposal_id",
            sa.Text(),
            sa.ForeignKey("action_proposals.proposal_id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("seq", sa.Integer(), nullable=False),
        sa.Column(
            "project_id",
            sa.Text(),
            sa.ForeignKey("projects.project_id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "connection_id",
            sa.Text(),
            sa.ForeignKey("connections.connection_id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("source", sa.Text(), nullable=False),
        sa.Column("entity", sa.Text(), nullable=False),
        sa.Column("entity_kind", sa.Text(), nullable=False),
        sa.Column("campaign_id", sa.Text(), nullable=False),
        sa.Column("action_type", sa.Text(), nullable=False),
        sa.Column("params", sa.Text(), nullable=False),
        sa.Column("before_state", sa.Text(), nullable=False),
        sa.Column("after_state", sa.Text(), nullable=False),
        sa.Column("inverse", sa.Text(), nullable=False),
        sa.Column("warnings", sa.Text(), nullable=False),
        sa.Column("live_read_at", sa.Text(), nullable=False),
        sa.Column("payload_digest", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("updated_at", sa.Text(), nullable=False),
        sa.CheckConstraint(f"status IN ({STATUSES})", name="ck_proposal_actions_status"),
        sa.UniqueConstraint("proposal_id", "seq", name="uq_proposal_actions_seq"),
    )
    op.create_index(
        "ix_proposal_actions_entity", "proposal_actions", ["source", "connection_id", "entity", "status"]
    )
    op.create_index("ix_proposal_actions_status", "proposal_actions", ["project_id", "status"])
    op.create_table(
        "action_events",
        sa.Column("event_id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column(
            "action_id",
            sa.Text(),
            sa.ForeignKey("proposal_actions.action_id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("at", sa.Text(), nullable=False),
        sa.Column("from_status", sa.Text()),
        sa.Column("to_status", sa.Text(), nullable=False),
        sa.Column("actor", sa.Text(), nullable=False),
        sa.Column("detail", sa.Text()),
    )
    op.create_index("ix_action_events_action_id", "action_events", ["action_id", "event_id"])
    for trigger in TRIGGERS:
        op.execute(trigger)


def downgrade() -> None:
    """Migrations are forward-only (T-05)."""
    raise NotImplementedError("state migrations are forward-only")
