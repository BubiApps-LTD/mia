# SPDX-License-Identifier: AGPL-3.0-only

"""Deleting a project removes its write proposals and their audit too (P12.17, KR9).

``project_deletions`` names a project while ``ProjectStore.delete_project`` removes it: the row is written
and deleted again inside that one transaction, so outside it the table is always empty. The five triggers
that keep proposals, actions, audit events, approvals and dispatch intents immutable are recreated with a
``WHEN`` clause that lets a row go only while its project is named there; every other delete is still
refused.

Revision ID: 0021
Revises: 0020
"""

import sqlalchemy as sa
from alembic import op

revision = "0021"
down_revision = "0020"
branch_labels = None
depends_on = None

_PROJECT_GOING = "OLD.project_id NOT IN (SELECT project_id FROM project_deletions)"
_ACTION_GOING = (
    "NOT EXISTS (SELECT 1 FROM proposal_actions a JOIN project_deletions d ON d.project_id = a.project_id"
    " WHERE a.action_id = OLD.action_id)"
)

# (trigger, table, guard, message): the messages are the ones revisions 0014 and 0016 raise.
_GUARDED = (
    (
        "tr_action_proposals_no_delete",
        "action_proposals",
        _PROJECT_GOING,
        "proposals are an immutable record",
    ),
    (
        "tr_proposal_actions_no_delete",
        "proposal_actions",
        _PROJECT_GOING,
        "proposal actions are an immutable record",
    ),
    ("tr_action_events_no_delete", "action_events", _ACTION_GOING, "the action audit log is append-only"),
    ("tr_action_approvals_no_delete", "action_approvals", _ACTION_GOING, "approvals are an immutable record"),
    (
        "tr_action_dispatches_no_delete",
        "action_dispatches",
        _ACTION_GOING,
        "dispatch intents are an immutable record",
    ),
)


def upgrade() -> None:
    op.create_table(
        "project_deletions",
        sa.Column("project_id", sa.Text(), primary_key=True),
    )
    for name, table, guard, message in _GUARDED:
        op.execute(f"DROP TRIGGER {name}")
        op.execute(
            f"""CREATE TRIGGER {name} BEFORE DELETE ON {table} WHEN {guard}
    BEGIN SELECT RAISE(ABORT, '{message}'); END"""
        )


def downgrade() -> None:
    """Migrations are forward-only (T-05)."""
    raise NotImplementedError("state migrations are forward-only")
