# SPDX-License-Identifier: AGPL-3.0-only

"""Write guardrails (P9.02, S-05): budget limits, the settings audit log and per-action guardrail results.

The master switch, per-platform/per-action enablement and the numeric limits are ``settings`` keys
(``writes.*``); the per-entity daily budget ceilings and per-account daily increase limits get their own
table. Every guardrail setting change is one row of the append-only ``write_setting_events``. Each proposed
action keeps its guardrail checks, the budget increase it reserves and whether approving it needs
re-authentication; these join the fixed payload columns.

Revision ID: 0015
Revises: 0014
"""

import sqlalchemy as sa
from alembic import op

revision = "0015"
down_revision = "0014"
branch_labels = None
depends_on = None

PAYLOAD = (
    "params",
    "before_state",
    "after_state",
    "inverse",
    "payload_digest",
    "entity",
    "connection_id",
    "guardrails",
    "budget_increase",
    "budget_currency",
    "reauth_required",
)

TRIGGERS = (
    "DROP TRIGGER tr_proposal_actions_payload_fixed",
    f"""CREATE TRIGGER tr_proposal_actions_payload_fixed BEFORE UPDATE OF {", ".join(PAYLOAD)}
    ON proposal_actions
    BEGIN SELECT RAISE(ABORT, 'the payload of a proposed action never changes'); END""",
    """CREATE TRIGGER tr_write_setting_events_no_update BEFORE UPDATE ON write_setting_events
    BEGIN SELECT RAISE(ABORT, 'the write settings audit log is append-only'); END""",
    """CREATE TRIGGER tr_write_setting_events_no_delete BEFORE DELETE ON write_setting_events
    BEGIN SELECT RAISE(ABORT, 'the write settings audit log is append-only'); END""",
)


def upgrade() -> None:
    with op.batch_alter_table("proposal_actions", recreate="never") as batch:
        batch.add_column(sa.Column("guardrails", sa.Text(), nullable=False, server_default="[]"))
        batch.add_column(sa.Column("budget_increase", sa.Text()))
        batch.add_column(sa.Column("budget_currency", sa.Text()))
        batch.add_column(sa.Column("reauth_required", sa.Integer(), nullable=False, server_default="0"))
    op.create_table(
        "write_budget_limits",
        sa.Column(
            "connection_id",
            sa.Text(),
            sa.ForeignKey("connections.connection_id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("scope", sa.Text(), primary_key=True),
        sa.Column("entity", sa.Text(), primary_key=True),
        sa.Column("amount", sa.Text(), nullable=False),
        sa.Column("currency", sa.Text(), nullable=False),
        sa.Column("updated_at", sa.Text(), nullable=False),
        sa.CheckConstraint("scope IN ('entity', 'account')", name="ck_write_budget_limits_scope"),
        sa.CheckConstraint("(scope = 'account') = (entity = '')", name="ck_write_budget_limits_entity"),
    )
    op.create_table(
        "write_setting_events",
        sa.Column("event_id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("at", sa.Text(), nullable=False),
        sa.Column("actor", sa.Text(), nullable=False),
        sa.Column("setting", sa.Text(), nullable=False),
        sa.Column("value", sa.Text(), nullable=False),
    )
    for trigger in TRIGGERS:
        op.execute(trigger)


def downgrade() -> None:
    """Migrations are forward-only (T-05)."""
    raise NotImplementedError("state migrations are forward-only")
