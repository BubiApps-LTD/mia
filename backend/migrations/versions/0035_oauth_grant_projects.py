# SPDX-License-Identifier: AGPL-3.0-only

"""An OAuth grant can be restricted to projects (P17.23, U-09).

- ``oauth_codes.projects``: the projects chosen on the consent page, a JSON list of project IDs; NULL = every
  project (the default, and every code issued before this revision).
- ``oauth_grants.all_projects``: 1 = every project (portfolio included), 0 = only the projects in
  ``oauth_grant_projects``. Existing grants keep every project.
- ``oauth_grant_projects``: one row per (grant, project), like ``mcp_token_projects``. Deleting a project
  removes its rows and revokes a grant left without any project.

Revision ID: 0035
Revises: 0034
"""

import sqlalchemy as sa
from alembic import op

revision = "0035"
down_revision = "0034"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("oauth_codes", sa.Column("projects", sa.Text(), nullable=True))
    op.add_column(
        "oauth_grants",
        sa.Column("all_projects", sa.Integer(), nullable=False, server_default=sa.text("1")),
    )
    op.create_table(
        "oauth_grant_projects",
        sa.Column(
            "grant_id",
            sa.Text(),
            sa.ForeignKey("oauth_grants.grant_id", ondelete="RESTRICT"),
            primary_key=True,
        ),
        sa.Column(
            "project_id",
            sa.Text(),
            sa.ForeignKey("projects.project_id", ondelete="RESTRICT"),
            primary_key=True,
        ),
    )


def downgrade() -> None:
    """Migrations are forward-only (T-05)."""
    raise NotImplementedError("state migrations are forward-only")
