# SPDX-License-Identifier: AGPL-3.0-only

"""Open key and review requests (P24.10): which single-use human pages are still open, one body for the panel
and MCP (R-MCP).

``open_requests`` is the body of ``GET /api/human-links/open`` (``listOpenHumanRequests``, the Connections
page's "Open requests" section) and of the MCP tool ``human_requests_list``; Home's "Needs you" count of open
key links reads it too (P24.02). A request is a ``human_links`` row (``mia.state.human_links``) of purpose
``credential`` (key entry, a write key when its digest is ``WRITE_KEY_MARK``), ``oauth`` (a source sign-in)
or ``review`` (one action's review page) that is still unused and unexpired. Only pages a human can still
open count (KARAR review r1): the pending OAuth sign-in a "Sign in with ..." writes for the provider's return
(principal ``sign_in:...``) is no page, a review link whose action was decided elsewhere (Approvals) no
longer takes a decision, and a review link whose action is gone (its project was deleted, P24.20) is a 404.

- **No link secret (U-08):** a request carries its purpose, requester, project, what it is for (the
  connection or the action) and when it was made and expires; never the link's clear ID, its hash or its
  payload digest. Cancelling stays with the link tools that made it (a new link, or the link expiring).
- **Requester:** ``human_links.principal`` read as a name: the token's name, the OAuth client's name for a
  grant, "Setup" for the setup principal, "Agent" for a principal that no longer exists. Names and the
  connection's display name were typed by people: untrusted text (S-08).
- **U-09:** ``projects`` limits the requests to those projects (a restricted token); a request bound to no
  project (an unclaimed account-level connection's key) is then left out. ``project`` filters to one.
"""

from datetime import UTC, datetime
from typing import Final, Literal

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import Engine, and_, literal_column, not_, or_, select

from mia.actions.state_machine import PENDING
from mia.manage.user_oauth import SIGN_IN_PREFIX
from mia.state.human_links import WRITE_KEY_MARK
from mia.state.schema import (
    connections,
    human_links,
    mcp_tokens,
    oauth_clients,
    oauth_grants,
    projects,
    proposal_actions,
)

__all__ = [
    "OPEN_PURPOSES",
    "OpenRequest",
    "OpenRequests",
    "RequestPurpose",
    "open_requests",
]

RequestPurpose = Literal["credential", "oauth", "review"]
OPEN_PURPOSES: Final[tuple[str, ...]] = ("credential", "oauth", "review")
SETUP_PRINCIPAL: Final = "setup"
SETUP_NAME: Final = "Setup"
UNKNOWN_REQUESTER: Final = "Agent"


class OpenRequest(BaseModel):
    """One single-use human page that is still open; never its link."""

    model_config = ConfigDict(extra="forbid")

    purpose: RequestPurpose = Field(
        description="credential: a key entry page; oauth: a source sign-in page; review: one action's review."
    )
    write_key: bool = Field(description="A credential page for a connection's separate write key (D-13).")
    requester: str = Field(description="Who asked: the token's or OAuth client's name, or Setup (untrusted).")
    project_id: str | None = Field(
        description="The project the page is bound to; null for installation-wide."
    )
    project_name: str | None = Field(description="That project's name (untrusted).")
    connection_id: str | None = Field(description="credential and oauth: the connection the key is for.")
    connection_name: str | None = Field(description="That connection's display name (untrusted).")
    action_id: str | None = Field(description="review: the action waiting for the human's decision.")
    created_at: str = Field(description="When the agent asked, ISO 8601 UTC.")
    expires_at: str = Field(description="When the page stops opening, ISO 8601 UTC.")


class OpenRequests(BaseModel):
    """Every open request the caller may see, soonest to expire first."""

    model_config = ConfigDict(extra="forbid")

    requests: list[OpenRequest]


def _iso(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def open_requests(
    engine: Engine,
    *,
    projects_allowed: frozenset[str] | None = None,
    project: str | None = None,
    now: datetime | None = None,
) -> OpenRequests:
    """The open credential, sign-in and review links; ``projects_allowed`` ``None`` sees every one (the panel,
    an all-projects token), else only links bound to one of those projects (U-09)."""
    at = _iso(datetime.now(UTC) if now is None else now)
    h = human_links.c
    conditions = [
        h.purpose.in_(OPEN_PURPOSES),
        h.used_at.is_(None),
        h.expires_at > at,
        not_(h.principal.startswith(SIGN_IN_PREFIX, autoescape=True)),
        # a review link is open only while its action exists and waits; a project delete removes the action
        # but not the link, and the outer join's NULL status must not count it (P24.20: the page is a 404)
        or_(h.purpose != "review", proposal_actions.c.status == PENDING),
    ]
    if project is not None:
        conditions.append(h.project_id == project)
    if projects_allowed is not None:
        if not projects_allowed:
            return OpenRequests(requests=[])
        conditions.append(h.project_id.in_(sorted(projects_allowed)))
    with engine.connect() as conn:
        rows = conn.execute(
            select(
                h.purpose,
                h.subject,
                h.payload_digest,
                h.principal,
                h.project_id,
                h.created_at,
                h.expires_at,
                projects.c.name.label("project_name"),
                connections.c.display_name.label("connection_name"),
            )
            .select_from(
                human_links.outerjoin(projects, projects.c.project_id == h.project_id)
                .outerjoin(
                    connections,
                    and_(h.purpose != "review", connections.c.connection_id == h.subject),
                )
                .outerjoin(
                    proposal_actions,
                    and_(h.purpose == "review", proposal_actions.c.action_id == h.subject),
                )
            )
            .where(*conditions)
            .order_by(h.expires_at, h.created_at, literal_column("human_links.rowid"))
        ).all()
        names = _requester_names(engine, {r.principal for r in rows})
    requests = [
        OpenRequest(
            purpose=r.purpose,
            write_key=r.purpose == "credential" and r.payload_digest == WRITE_KEY_MARK,
            requester=names.get(r.principal, UNKNOWN_REQUESTER),
            project_id=r.project_id,
            project_name=r.project_name,
            connection_id=None if r.purpose == "review" else r.subject,
            connection_name=None if r.purpose == "review" else r.connection_name,
            action_id=r.subject if r.purpose == "review" else None,
            created_at=r.created_at,
            expires_at=r.expires_at,
        )
        for r in rows
    ]
    return OpenRequests(requests=requests)


def _requester_names(engine: Engine, principals: set[str]) -> dict[str, str]:
    """Each principal's name: a token's, an OAuth grant's client's, or Setup; unknown ones are absent."""
    if not principals:
        return {}
    wanted = sorted(principals)
    names: dict[str, str] = {}
    with engine.connect() as conn:
        for r in conn.execute(
            select(mcp_tokens.c.token_id, mcp_tokens.c.name).where(mcp_tokens.c.token_id.in_(wanted))
        ):
            names[r.token_id] = r.name
        for r in conn.execute(
            select(oauth_grants.c.grant_id, oauth_clients.c.name)
            .select_from(
                oauth_grants.outerjoin(oauth_clients, oauth_clients.c.client_id == oauth_grants.c.client_id)
            )
            .where(oauth_grants.c.grant_id.in_(wanted))
        ):
            names.setdefault(r.grant_id, r.name or "OAuth client")
    if SETUP_PRINCIPAL in principals:
        names.setdefault(SETUP_PRINCIPAL, SETUP_NAME)
    return names
