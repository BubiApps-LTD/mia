# SPDX-License-Identifier: AGPL-3.0-only

"""Project memory: notes, held writes and append-only revisions (P18.03, ADR-0050).

- ``memory_notes``: the current state of each note, one row per (project, slug); ``note_id`` is the rowid
  the full-text index points at.
- ``memory_revisions``: one full snapshot per write (agent, owner, import, system). Triggers refuse every
  UPDATE and DELETE except while the project is named in ``project_deletions`` (the 0021 pattern) or the
  note is named in ``memory_note_deletions`` (an owner-approved delete of an archived note, P18.13).
- ``memory_proposals``: writes held for review (ADR-0052); agents never read a pending one.
- ``memory_note_deletions``: names a note while its deletion runs, inside that one transaction only.
- ``memory_fts``: an FTS5 external-content index over title, summary and body of ``memory_notes``, kept
  by ``mia.memory.store`` in the same transaction as the write.

Revision ID: 0036
Revises: 0035
"""

import sqlalchemy as sa
from alembic import op

revision = "0036"
down_revision = "0035"
branch_labels = None
depends_on = None

_AUTHOR_KINDS = "author_kind IN ('agent', 'owner', 'import', 'system')"
_ACTIONS = "action IN ('create', 'update', 'archive', 'restore', 'revert', 'delete')"
_GUARD = (
    "OLD.project_id NOT IN (SELECT project_id FROM project_deletions)"
    " AND OLD.note_id NOT IN (SELECT note_id FROM memory_note_deletions)"
)


def _snapshot() -> list[sa.Column]:  # type: ignore[type-arg]
    """The note fields every revision and proposal carries in full."""
    return [
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("summary", sa.Text(), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("verified_at", sa.Text(), nullable=True),
        sa.Column("review_by", sa.Text(), nullable=True),
        sa.Column("as_of", sa.Text(), nullable=True),
        sa.Column("supersedes", sa.Text(), nullable=True),
        sa.Column("links", sa.Text(), nullable=False),
    ]


def _author() -> list[sa.Column]:  # type: ignore[type-arg]
    return [
        sa.Column("author_kind", sa.Text(), nullable=False),
        sa.Column("actor", sa.Text(), nullable=True),
        sa.Column("client_name", sa.Text(), nullable=True),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("sources", sa.Text(), nullable=False),
        sa.Column("created_at", sa.Text(), nullable=False),
    ]


def upgrade() -> None:
    op.create_table(
        "memory_notes",
        sa.Column("note_id", sa.Integer(), primary_key=True),
        sa.Column(
            "project_id",
            sa.Text(),
            sa.ForeignKey("projects.project_id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("slug", sa.Text(), nullable=False),
        *_snapshot(),
        sa.Column("confirmed_revision", sa.Integer(), nullable=True),
        sa.Column("current_revision", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.Text(), nullable=False),
        sa.Column("updated_at", sa.Text(), nullable=False),
        sa.UniqueConstraint("project_id", "slug", name="uq_memory_notes_project_slug"),
        sa.CheckConstraint("status IN ('active', 'archived')", name="ck_memory_notes_status"),
    )
    op.create_table(
        "memory_revisions",
        sa.Column("revision_id", sa.Integer(), primary_key=True),
        sa.Column(
            "note_id",
            sa.Integer(),
            sa.ForeignKey("memory_notes.note_id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("project_id", sa.Text(), nullable=False),
        sa.Column("slug", sa.Text(), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("base_revision", sa.Integer(), nullable=True),
        sa.Column("action", sa.Text(), nullable=False),
        sa.Column("reverted_from", sa.Integer(), nullable=True),
        *_snapshot(),
        *_author(),
        sa.UniqueConstraint("note_id", "revision", name="uq_memory_revisions_note_revision"),
        sa.CheckConstraint(_AUTHOR_KINDS, name="ck_memory_revisions_author_kind"),
        sa.CheckConstraint(_ACTIONS, name="ck_memory_revisions_action"),
        sa.CheckConstraint(
            "author_kind <> 'agent' OR (reason IS NOT NULL AND reason <> '')",
            name="ck_memory_revisions_agent_reason",
        ),
    )
    op.create_index("ix_memory_revisions_project_id", "memory_revisions", ["project_id", "created_at"])
    op.create_table(
        "memory_proposals",
        sa.Column("proposal_id", sa.Text(), primary_key=True),
        sa.Column(
            "project_id",
            sa.Text(),
            sa.ForeignKey("projects.project_id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("slug", sa.Text(), nullable=False),
        sa.Column("note_id", sa.Integer(), nullable=True),
        sa.Column("base_revision", sa.Integer(), nullable=True),
        sa.Column("action", sa.Text(), nullable=False),
        sa.Column("reverted_from", sa.Integer(), nullable=True),
        *_snapshot(),
        *_author(),
        sa.Column("proposal_status", sa.Text(), nullable=False),
        sa.Column("decided_at", sa.Text(), nullable=True),
        sa.Column("decided_by", sa.Text(), nullable=True),
        sa.Column("decision_note", sa.Text(), nullable=True),
        sa.CheckConstraint(_AUTHOR_KINDS, name="ck_memory_proposals_author_kind"),
        sa.CheckConstraint(_ACTIONS, name="ck_memory_proposals_action"),
        sa.CheckConstraint(
            "proposal_status IN ('pending', 'approved', 'rejected')", name="ck_memory_proposals_status"
        ),
    )
    op.create_index(
        "ix_memory_proposals_project_id", "memory_proposals", ["project_id", "proposal_status", "created_at"]
    )
    op.create_table(
        "memory_note_deletions",
        sa.Column("note_id", sa.Integer(), primary_key=True),
    )
    op.execute(
        "CREATE VIRTUAL TABLE memory_fts USING fts5("
        "title, summary, body, content='memory_notes', content_rowid='note_id',"
        " tokenize='unicode61 remove_diacritics 2')"
    )
    for verb in ("UPDATE", "DELETE"):
        op.execute(
            f"""CREATE TRIGGER tr_memory_revisions_no_{verb.lower()} BEFORE {verb} ON memory_revisions
    WHEN {_GUARD}
    BEGIN SELECT RAISE(ABORT, 'memory revisions are append-only'); END"""
        )


def downgrade() -> None:
    """Migrations are forward-only (T-05)."""
    raise NotImplementedError("state migrations are forward-only")
