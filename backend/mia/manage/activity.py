# SPDX-License-Identifier: AGPL-3.0-only

"""The Activity stream (P24.03, ADR-0060): who did what and when, one body for the panel and MCP (R-MCP).

``activity_page`` is the body of ``GET /api/activity`` (``listActivity``) and of the MCP tool
``activity_list``; ``activity_export`` (``render_export``) the body of ``GET /api/activity/export``
(``exportActivity``) and of ``activity_list(export_format=...)``. Nine kinds of event merge, newest first:

- ``agent``: MCP calls (``mcp_calls``). Calls of one token on one project whose gaps are under
  ``SESSION_GAP`` (15 minutes) form one session row; a call at exactly 15 minutes starts a new one. Every
  helper token of ``mia agent-header`` is one agent, the local agent (P24.80): its calls group as
  ``token_id`` ``local_agent``, actor ``Local agent (agent-header)``, also after the sweep removed the
  token row (known by its ``hlp_`` ID).
- ``action``: transitions of an ad action (``action_events``), with the reject reason code (P24.12).
- ``memory``: memory revisions (``memory_revisions``), held writes and their decisions (``memory_proposals``).
- ``pull``: scheduled and manual pulls that finished or failed (``jobs``).
- ``publish``: data generations published for agents (``generations``); installation-wide.
- ``write_setting``: write-setting changes (``write_setting_events``); an access event.
- ``token``: agent tokens created and revoked (``mcp_tokens``); an access event. Helper tokens make none;
  the local agent grant reads "Local agent allowed" / "Local agent access revoked", with no detail (P24.80).
- ``sign_in``: panel sign-ins (``panel_sessions``), actor "Admin"; an access event.
- ``human_link``: outcomes of single-use human links (``human_links``); an access event.

A pull belongs to the projects its connection owned or was bound to when the pull was queued: a binding made
later (a campaign moved to another project) does not hand older pulls to the new project (P24 review r1).
Free text (``detail``) is masked for secrets before any reader sees it: the values this process's redactor
knows and the credential shapes MIA refuses in tool arguments (P24 review r1).

Summaries are built only from tool names, kinds, statuses and validated identifiers (project, table, slug,
action ID; ``IDENTIFIER``); SQL text is never parsed. A session's summary marks a tool whose every call in
it failed ``(failed)`` (P24.96), so a refused ``actions_propose`` never reads as a suggested change. Text
an agent, a person or a source wrote (call arguments, errors, notes, token names, reasons) is in ``detail``
or ``calls[]``: untrusted (S-08), shown in the untrusted frame. No event holds a token, a token hash, a
panel session ID or a link ID or hash (U-08): a panel actor is "Admin", a link is its purpose.

``Viewer`` says what a caller sees (U-09; the defaults of the P24 spec): the panel and an all-projects
``admin`` token see everything. A token restricted to projects sees only events of its projects (never a
"project unknown" event, never an installation-wide one); a project shared with another project is trimmed
to the caller's projects, and its free text is left out. A caller without ``admin`` sees its own calls, the
data, source, memory and action events of its projects, and other tokens' calls as tool name and time only;
access events go only to ``admin``.
"""

import base64
import binascii
import csv
import hashlib
import io
import json
import re
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from typing import Final, Literal, get_args

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import Engine, select

from mia.mcp.secret_guard import secret_shapes
from mia.mcp.tokens import GRANT_KIND, GRANT_NAME, HELPER_ID_PREFIX
from mia.memory.screen import vault_matcher
from mia.state.schema import (
    action_events,
    connections,
    generations,
    human_links,
    mcp_calls,
    mcp_token_projects,
    mcp_tokens,
    memory_proposals,
    memory_revisions,
    oauth_clients,
    oauth_grants,
    panel_sessions,
    project_bindings,
    projects,
    proposal_actions,
    write_setting_events,
)
from mia.state.schema import (
    jobs as jobs_table,
)
from mia.vault import REDACTOR, Redactor, Vault
from mia.vault.redact import REDACTED

__all__ = [
    "ACCESS_KINDS",
    "ACTIVITY_KINDS",
    "EXPORT_MAX",
    "PAGE_DEFAULT",
    "PAGE_MAX",
    "SESSION_GAP",
    "ActivityActor",
    "ActivityCall",
    "ActivityCursorError",
    "ActivityEvent",
    "ActivityFilters",
    "ActivityKind",
    "ActivityPage",
    "ActivityProject",
    "ExportFormat",
    "Viewer",
    "activity_events",
    "activity_page",
    "csv_cell",
    "render_export",
]

ActivityKind = Literal[
    "agent", "action", "memory", "pull", "publish", "write_setting", "token", "sign_in", "human_link"
]
ActivityActor = Literal["admin", "agent", "mia"]
ExportFormat = Literal["csv", "jsonl"]
ACTIVITY_KINDS: Final[tuple[str, ...]] = get_args(ActivityKind)
ACCESS_KINDS: Final = frozenset({"write_setting", "token", "sign_in", "human_link"})
"""Access events: only an ``admin`` caller sees them."""
SESSION_GAP: Final = timedelta(minutes=15)
SESSION_CALLS: Final = 50
"""A session row carries its newest calls up to this many; ``call_count`` counts them all."""
PAGE_DEFAULT: Final = 50
PAGE_MAX: Final = 200
EXPORT_MAX: Final = 50_000
IDENTIFIER: Final = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:/-]{0,63}$")
"""A value of ``SUMMARY_KEYS`` is named in a summary only when it looks like an identifier."""
SUMMARY_KEYS: Final = ("project", "table", "slug", "action_id", "proposal_id", "connection_id")
FORMULA_START: Final = ("=", "+", "-", "@", "\t", "\r")
ADMIN: Final = "Admin"
MIA: Final = "MIA"
OTHER_AGENT: Final = "Another agent"
NO_TOKEN: Final = "No token"  # noqa: S105 - a label, not a secret
LOCAL_AGENT_KEY: Final = "local_agent"
"""The ``token_id`` of every event of a helper token (P24.80): its many short-lived tokens are one agent."""
LOCAL_AGENT_NAME: Final = GRANT_NAME
"""The actor of a helper token's events, ``Local agent (agent-header)`` (P24.80)."""
LINK_PURPOSES: Final = {
    "credential": "Key entry link",
    "oauth": "Sign-in link",
    "admin_setup": "Admin setup link",
    "token_reveal": "Token reveal link",
    "review": "Review link",
    "confirm": "Confirm link",
}


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ActivityProject(_Body):
    project_id: str
    name: str = Field(description="Typed by a person: untrusted (S-08).")


class ActivityCall(_Body):
    at: str
    tool: str = Field(description="The tool name the agent called; untrusted (S-08).")
    summary: str = Field(description="The tool name and validated identifiers only.")
    arguments: str | None = Field(
        default=None, description="The redacted argument summary; null when the caller may not see it."
    )
    error: str | None = Field(default=None, description="The error the agent saw; null on success or hidden.")
    duration_ms: int | None = Field(
        default=None, description="How long the call took; null when the caller may not see it."
    )
    row_count: int | None = Field(
        default=None, description="Rows the call returned on a result page; null for other results or hidden."
    )


class ActivityEvent(_Body):
    event_id: str = Field(description="Stable within its kind; never a token, session or link ID.")
    at: str = Field(description="ISO 8601 UTC; a session's last call.")
    kind: ActivityKind
    actor_kind: ActivityActor
    actor: str = Field(description="'Admin', 'MIA' or the agent token's name (untrusted, S-08).")
    token_id: str | None = Field(
        default=None, description="The agent token; null when not the caller's to see."
    )
    projects: list[ActivityProject] = Field(
        description="The projects the event belongs to; empty = installation-wide or project unknown."
    )
    summary: str = Field(description="Built from kinds, statuses and validated identifiers only.")
    detail: str | None = Field(default=None, description="Agent, human or source text: untrusted (S-08).")
    error: bool = Field(default=False, description="True for a failed pull, call or step.")
    first_at: str | None = Field(default=None, description="A session's first call.")
    call_count: int | None = Field(default=None, description="A session's number of calls.")
    error_count: int | None = Field(default=None, description="A session's calls that ended in an error.")
    calls: list[ActivityCall] = Field(default_factory=list, description="A session's newest calls first.")


class ActivityPage(_Body):
    events: list[ActivityEvent]
    next_cursor: str | None = Field(
        description="Pass it as cursor for the next, older page; null at the end."
    )


@dataclass(frozen=True)
class Viewer:
    """Who reads: ``projects`` None = every project (the panel, an all-projects token)."""

    projects: frozenset[str] | None = None
    admin: bool = True
    token_id: str | None = None


PANEL: Final = Viewer()


@dataclass(frozen=True)
class ActivityFilters:
    project: str | None = None
    kind: ActivityKind | None = None
    actor: ActivityActor | None = None
    since: datetime | None = None
    until: datetime | None = None


class ActivityCursorError(ValueError):
    """A cursor that is not one this stream gave out."""


# --- time and identifiers -----------------------------------------------------------------------------------


def _parse(text: str | None) -> datetime | None:
    if not text:
        return None
    try:
        moment = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    return moment.replace(tzinfo=UTC) if moment.tzinfo is None else moment.astimezone(UTC)


def _iso(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _label(at: str) -> str:
    """``2026-12-21 14:05 UTC``: the one time format of operator text."""
    return at[:16].replace("T", " ") + " UTC"


def _norm(text: str | None) -> str | None:
    moment = _parse(text)
    return None if moment is None else _iso(moment)


def _ident(value: object) -> str | None:
    return value if isinstance(value, str) and IDENTIFIER.match(value) else None


def call_summary(tool: str, arguments: str | None) -> str:
    """The tool name with the identifiers among its arguments; any other argument text is never shown here."""
    name = _ident(tool) or "unknown tool"
    if arguments is None:
        return name
    try:
        parsed = json.loads(arguments)
    except ValueError:
        return name
    if not isinstance(parsed, dict):
        return name
    parts = [f"{key} {ident}" for key in SUMMARY_KEYS if (ident := _ident(parsed.get(key))) is not None]
    return f"{name} ({', '.join(parts)})" if parts else name


# --- loading ------------------------------------------------------------------------------------------------


@dataclass
class _Lookup:
    project_names: dict[str, str]
    token_names: dict[str, str]
    token_projects: dict[str, list[str]]
    connection_projects: dict[str, list[tuple[str, str]]]
    """Per connection: (project, since) pairs; an owner's since is "" (always), a binding's its creation."""
    source_projects: dict[str, list[tuple[str, str]]]
    helper_tokens: frozenset[str] = frozenset()
    """The ``kind=helper`` token IDs still stored; a swept one is known by ``HELPER_ID_PREFIX`` (P24.80)."""

    def is_helper(self, token_id: str | None) -> bool:
        return token_id is not None and (
            token_id in self.helper_tokens or token_id.startswith(HELPER_ID_PREFIX)
        )

    def group(self, token_id: str | None) -> str | None:
        """The agent a call belongs to: ``LOCAL_AGENT_KEY`` for every helper token, else the token itself."""
        return LOCAL_AGENT_KEY if self.is_helper(token_id) else token_id

    def pull_projects(self, source_id: str, queued: str | None) -> list[str]:
        """The projects of a pull queued at ``queued`` (``_norm``): owners, and bindings made before it.

        Both times are compared at whole seconds, the coarsest precision either is stored at (a binding's
        ``created_at`` is written to the second, a job's to the microsecond), and a binding made in the same
        second as the pull does not count: within that second the order is unknown, so the pull stays with
        the owner only and a project bound a moment later never sees it (U-09, P24 root cause).
        """
        pairs = self.connection_projects.get(source_id)
        if pairs is None:  # an older record names the connector
            pairs = self.source_projects.get(source_id, [])
        return sorted({p for p, since in pairs if since == "" or (queued is not None and since < queued)})

    def projects(self, ids: Iterable[str | None]) -> list[ActivityProject]:
        seen = sorted({i for i in ids if i})
        return [ActivityProject(project_id=i, name=self.project_names.get(i, i)) for i in seen]

    def token(self, token_id: str | None) -> str:
        if token_id is None:
            return NO_TOKEN
        if token_id == LOCAL_AGENT_KEY or self.is_helper(token_id):
            return LOCAL_AGENT_NAME
        return self.token_names.get(token_id, "Agent")

    def actor(self, actor: str) -> tuple[ActivityActor, str, str | None]:
        """``token:<id>`` / ``panel:<session>`` / ``cli`` / ``system`` as kind, name, token; no session ID."""
        if actor.startswith("token:"):
            token_id = actor.removeprefix("token:")
            return "agent", self.token(token_id), self.group(token_id)
        if actor.startswith("panel") or actor == "cli":
            return "admin", ADMIN, None
        return "mia", MIA, None


def _lookup(engine: Engine) -> _Lookup:
    with engine.connect() as conn:
        names = {r.project_id: r.name for r in conn.execute(select(projects.c.project_id, projects.c.name))}
        tokens: dict[str, str] = {}
        helpers: set[str] = set()
        for t in conn.execute(select(mcp_tokens.c.token_id, mcp_tokens.c.name, mcp_tokens.c.kind)):
            tokens[t.token_id] = t.name
            if t.kind == "helper":
                helpers.add(t.token_id)
        clients = {
            r.client_id: r.name for r in conn.execute(select(oauth_clients.c.client_id, oauth_clients.c.name))
        }
        for r in conn.execute(select(oauth_grants.c.grant_id, oauth_grants.c.client_id)):
            tokens.setdefault(r.grant_id, clients.get(r.client_id, "OAuth client"))
        token_projects: dict[str, list[str]] = {}
        for r in conn.execute(select(mcp_token_projects)):
            token_projects.setdefault(r.token_id, []).append(r.project_id)
        conn_projects: dict[str, set[tuple[str, str]]] = {}
        source_projects: dict[str, set[tuple[str, str]]] = {}
        sources: dict[str, str] = {}
        for c in conn.execute(
            select(connections.c.connection_id, connections.c.source, connections.c.owner_project_id)
        ):
            sources[c.connection_id] = c.source
            conn_projects.setdefault(c.connection_id, set())
            if c.owner_project_id:
                conn_projects[c.connection_id].add((c.owner_project_id, ""))
        bound = select(
            project_bindings.c.connection_id, project_bindings.c.project_id, project_bindings.c.created_at
        )
        for b in conn.execute(bound):
            since = _norm(b.created_at) or "9999"  # an unreadable time gives no older pull away
            conn_projects.setdefault(b.connection_id, set()).add((b.project_id, since))
        for connection_id, owned in conn_projects.items():
            source = sources.get(connection_id)
            if source is not None:
                source_projects.setdefault(source, set()).update(owned)
    return _Lookup(
        project_names=names,
        token_names=tokens,
        token_projects=token_projects,
        connection_projects={k: sorted(v) for k, v in conn_projects.items()},
        source_projects={k: sorted(v) for k, v in source_projects.items()},
        helper_tokens=frozenset(helpers),
    )


@dataclass(frozen=True)
class _Call:
    call_id: int
    at: datetime
    token_id: str | None
    project_id: str | None
    tool: str
    arguments: str
    error: str | None
    duration_ms: int | None = None
    row_count: int | None = None


def _sessions(calls: list[_Call], look: _Lookup) -> list[ActivityEvent]:
    """One row per run of calls of one agent on one project whose gaps are under ``SESSION_GAP``; every
    helper token is the one local agent (P24.80), so its client's next token continues the session."""
    runs: dict[tuple[str | None, str | None], list[list[_Call]]] = {}
    for call in sorted(calls, key=lambda c: (c.at, c.call_id)):
        key = (look.group(call.token_id), call.project_id)
        groups = runs.setdefault(key, [])
        if groups and call.at - groups[-1][-1].at < SESSION_GAP:
            groups[-1].append(call)
        else:
            groups.append([call])
    events = []
    for (token_id, project_id), groups in runs.items():
        for group in groups:
            first, last = group[0], group[-1]
            errors = sum(1 for c in group if c.error is not None)
            names = [(_ident(c.tool) or "unknown tool", c.error is not None) for c in group]
            # P24.96: a tool whose every call here failed (a refusal included) is marked, so a refused
            # actions_propose never reads as a suggested change
            done = {name for name, failed in names if not failed}
            tools = sorted(n if n in done else f"{n} (failed)" for n in {name for name, _ in names})
            shown = ", ".join(tools[:5]) + (f" and {len(tools) - 5} more" if len(tools) > 5 else "")
            noun = "call" if len(group) == 1 else "calls"
            events.append(
                ActivityEvent(
                    event_id=f"session:{first.call_id:012d}",
                    at=_iso(last.at),
                    kind="agent",
                    actor_kind="agent",
                    actor=look.token(token_id),
                    token_id=token_id,
                    projects=look.projects([project_id]),
                    summary=f"{len(group)} {noun}: {shown}",
                    error=errors > 0,
                    first_at=_iso(first.at),
                    call_count=len(group),
                    error_count=errors,
                    calls=[
                        ActivityCall(
                            at=_iso(c.at),
                            tool=c.tool,
                            summary=call_summary(c.tool, c.arguments),
                            arguments=c.arguments,
                            error=c.error,
                            duration_ms=c.duration_ms,
                            row_count=c.row_count,
                        )
                        for c in reversed(group[-SESSION_CALLS:])
                    ],
                )
            )
    return events


def _agent_events(engine: Engine, look: _Lookup) -> list[ActivityEvent]:
    # every call is read: a session is the same row whatever the time filter cuts
    query = select(mcp_calls).order_by(mcp_calls.c.call_id)
    with engine.connect() as conn:
        rows = conn.execute(query).all()
    calls = [
        _Call(
            r.call_id, at, r.token_id, r.project_id, r.tool, r.arguments, r.error, r.duration_ms, r.row_count
        )
        for r in rows
        if (at := _parse(r.called_at)) is not None
    ]
    return _sessions(calls, look)


def _action_events(engine: Engine, look: _Lookup) -> list[ActivityEvent]:
    query = select(
        action_events,
        proposal_actions.c.project_id,
        proposal_actions.c.action_type,
        proposal_actions.c.proposal_id,
    ).select_from(
        action_events.join(proposal_actions, proposal_actions.c.action_id == action_events.c.action_id)
    )
    events = []
    with engine.connect() as conn:
        for r in conn.execute(query):
            at = _norm(r.at)
            if at is None:
                continue
            kind, name, token_id = look.actor(r.actor)
            action = _ident(r.action_id) or "action"
            action_type = _ident(r.action_type) or "change"
            to_status = _ident(r.to_status) or "unknown"
            if r.from_status is None:
                summary = f"Suggested change {action_type} as {action} ({to_status})"
            else:
                summary = f"Action {action} {action_type}: {_ident(r.from_status) or 'unknown'} → {to_status}"
            code = _ident(r.reason_code)
            if code is not None:
                summary += f", reason {code}"
            events.append(
                ActivityEvent(
                    event_id=f"action:{r.event_id:012d}",
                    at=at,
                    kind="action",
                    actor_kind=kind,
                    actor=name,
                    token_id=token_id,
                    projects=look.projects([r.project_id]),
                    summary=summary,
                    detail=r.detail,
                    error=to_status in ("failed", "reconciled_partially_applied"),
                )
            )
    return events


# The verb of a memory change on Home and Activity (P24.33, INDIE-16): "edited overview (revision 2)".
# "approve" and "confirm" are the words older captures and imports carry for a person's confirmation.
_MEMORY_VERBS: Final = {
    "create": "created",
    "update": "edited",
    "archive": "archived",
    "restore": "restored",
    "revert": "reverted",
    "delete": "deleted",
    "approve": "confirmed",
    "confirm": "confirmed",
}


def memory_summary(action: object, slug: object, revision: object) -> str:
    """A memory revision in words, verb first: "confirmed decisions (revision 1)". Only identifiers are
    shown: an unknown action reads "changed", a slug that is no identifier "note" (S-08)."""
    verb = _MEMORY_VERBS.get(action, "changed") if isinstance(action, str) else "changed"
    name = _ident(slug) or "note"
    number = revision if isinstance(revision, int) else "?"
    return f"{verb} {name} (revision {number})"


def _memory_actor(
    look: _Lookup, author_kind: str, actor: str | None
) -> tuple[ActivityActor, str, str | None]:
    if author_kind == "agent":
        return "agent", look.token(actor), look.group(actor)
    if author_kind in ("owner", "import"):
        return "admin", ADMIN, None
    return "mia", MIA, None


def _memory_events(engine: Engine, look: _Lookup) -> list[ActivityEvent]:
    events = []
    with engine.connect() as conn:
        for r in conn.execute(select(memory_revisions)):
            at = _norm(r.created_at)
            if at is None:
                continue
            kind, name, token_id = _memory_actor(look, r.author_kind, r.actor)
            slug = _ident(r.slug) or "note"
            events.append(
                ActivityEvent(
                    event_id=f"memory:{r.revision_id:012d}",
                    at=at,
                    kind="memory",
                    actor_kind=kind,
                    actor=name,
                    token_id=token_id,
                    projects=look.projects([r.project_id]),
                    summary=memory_summary(r.action, slug, r.revision),
                    detail=r.reason,
                )
            )
        for r in conn.execute(select(memory_proposals)):
            slug = _ident(r.slug) or "note"
            action = _ident(r.action) or "change"
            at = _norm(r.created_at)
            if at is not None:
                kind, name, token_id = _memory_actor(look, r.author_kind, r.actor)
                events.append(
                    ActivityEvent(
                        event_id=f"memory_held:{r.proposal_id}",
                        at=at,
                        kind="memory",
                        actor_kind=kind,
                        actor=name,
                        token_id=token_id,
                        projects=look.projects([r.project_id]),
                        summary=f"Memory {action} of {slug} held for review",
                        detail=r.reason,
                    )
                )
            decided = _norm(r.decided_at)
            if decided is not None and r.proposal_status in ("approved", "rejected"):
                summary = f"Held memory {action} of {slug} {r.proposal_status}"
                code = _ident(r.decision_code)
                if code is not None:
                    summary += f", reason {code}"
                events.append(
                    ActivityEvent(
                        event_id=f"memory_decided:{r.proposal_id}",
                        at=decided,
                        kind="memory",
                        actor_kind="admin",
                        actor=ADMIN,
                        projects=look.projects([r.project_id]),
                        summary=summary,
                        detail=r.decision_note,
                    )
                )
    return events


def _pull_events(engine: Engine, look: _Lookup) -> list[ActivityEvent]:
    query = select(jobs_table).where(jobs_table.c.kind == "pull", jobs_table.c.status.in_(("done", "failed")))
    events = []
    with engine.connect() as conn:
        for r in conn.execute(query):
            at = _norm(r.finished_at)
            if at is None:
                continue
            owners = look.pull_projects(r.source_id, _norm(r.created_at) or _norm(r.finished_at))
            failed = r.status == "failed"
            source = _ident(r.source_id) or "source"
            stream = _ident(r.stream) or "stream"
            requested = r.requested_by or ""
            kind, name, token_id = (
                look.actor("token:" + requested.removeprefix("mcp:"))
                if requested.startswith("mcp:")
                else ("admin", ADMIN, None)
                if requested == "panel"
                else ("mia", MIA, None)
            )
            events.append(
                ActivityEvent(
                    event_id=f"pull:{r.job_id:012d}",
                    at=at,
                    kind="pull",
                    actor_kind=kind,
                    actor=name,
                    token_id=token_id,
                    projects=look.projects(owners),
                    summary=f"Sync of {stream} from {source} {'failed' if failed else 'finished'}",
                    detail=r.error if failed else None,
                    error=failed,
                )
            )
    return events


def _publish_events(engine: Engine) -> list[ActivityEvent]:
    events = []
    with engine.connect() as conn:
        for r in conn.execute(select(generations.c.n, generations.c.published_at)):
            at = _norm(r.published_at)
            if at is not None:
                events.append(
                    ActivityEvent(
                        event_id=f"publish:{r.n:012d}",
                        at=at,
                        kind="publish",
                        actor_kind="mia",
                        actor=MIA,
                        projects=[],
                        summary=f"New data published for agents at {_label(at)}",
                    )
                )
    return events


def _sign_in_key(session_id: str) -> str:
    """A sign-in's ID part: a one-way digest of its session row, never the session ID itself (U-08).

    It depends on that row alone, so a session cleaned up between two pages shifts no other sign-in's ID and
    a cursor never shows a sign-in twice (P24.14); a row number would.
    """
    return hashlib.sha256(f"mia-activity-sign-in:{session_id}".encode()).hexdigest()[:16]


def _access_events(engine: Engine, look: _Lookup) -> list[ActivityEvent]:
    events = []
    with engine.connect() as conn:
        for r in conn.execute(select(write_setting_events)):
            at = _norm(r.at)
            if at is None:
                continue
            kind, name, token_id = look.actor(r.actor)
            setting = _ident(r.setting) or "a write setting"
            events.append(
                ActivityEvent(
                    event_id=f"write_setting:{r.event_id:012d}",
                    at=at,
                    kind="write_setting",
                    actor_kind=kind,
                    actor=name,
                    token_id=token_id,
                    projects=[],
                    summary=f"Changed {setting}",
                    detail=r.value,
                )
            )
        tokens = select(
            mcp_tokens.c.token_id,
            mcp_tokens.c.name,
            mcp_tokens.c.kind,
            mcp_tokens.c.created_at,
            mcp_tokens.c.revoked_at,
        )
        for r in conn.execute(tokens):
            if r.kind == "helper":
                continue  # P24.80: helper tokens are the local agent's sessions, not tokens a person made
            grant = r.kind == GRANT_KIND
            owned = look.projects(look.token_projects.get(r.token_id, []))
            for verb, when in (("created", r.created_at), ("revoked", r.revoked_at)):
                at = _norm(when)
                if at is None:
                    continue
                if grant:
                    summary = "Local agent allowed" if verb == "created" else "Local agent access revoked"
                else:
                    summary = f"Agent token {verb}"
                events.append(
                    ActivityEvent(
                        event_id=f"token_{verb}:{r.token_id}",
                        at=at,
                        kind="token",
                        actor_kind="admin",
                        actor=ADMIN,
                        token_id=LOCAL_AGENT_KEY if grant else r.token_id,
                        projects=owned,
                        summary=summary,
                        detail=None if grant else r.name,
                    )
                )
        for r in conn.execute(select(panel_sessions.c.session_id, panel_sessions.c.created_at)):
            at = _norm(r.created_at)
            if at is not None:
                events.append(
                    ActivityEvent(
                        event_id=f"sign_in:{at}:{_sign_in_key(r.session_id)}",
                        at=at,
                        kind="sign_in",
                        actor_kind="admin",
                        actor=ADMIN,
                        projects=[],
                        summary="Admin signed in to the panel",
                    )
                )
        query = (
            select(
                human_links.c.purpose,
                human_links.c.project_id,
                human_links.c.used_at,
                human_links.c.expires_at,
                human_links.c.created_at,
                human_links.c.outcome,
                human_links.c.outcome_reason,
            )
            .where(human_links.c.outcome != "pending")
            .order_by(human_links.c.created_at)
        )
        for n, r in enumerate(conn.execute(query).all(), 1):
            at = _norm(r.used_at) or _norm(r.expires_at)
            if at is None:
                continue
            expired = r.outcome == "expired"
            purpose = LINK_PURPOSES.get(r.purpose, "Human link")
            outcome = (_ident(r.outcome) or "done").replace("_", " ")
            events.append(
                ActivityEvent(
                    event_id=f"human_link:{at}:{n:06d}",
                    at=at,
                    kind="human_link",
                    actor_kind="mia" if expired else "admin",
                    actor=MIA if expired else ADMIN,
                    projects=look.projects([r.project_id]),
                    summary=f"{purpose}: {outcome}",
                    detail=r.outcome_reason,
                    error=r.outcome in ("failed", "saved_test_failed"),
                )
            )
    return events


def _all_events(engine: Engine, filters: ActivityFilters, look: _Lookup) -> list[ActivityEvent]:
    loaders = {
        "agent": lambda: _agent_events(engine, look),
        "action": lambda: _action_events(engine, look),
        "memory": lambda: _memory_events(engine, look),
        "pull": lambda: _pull_events(engine, look),
        "publish": lambda: _publish_events(engine),
        "access": lambda: _access_events(engine, look),
    }
    wanted = list(loaders)
    if filters.kind is not None:
        wanted = ["access" if filters.kind in ACCESS_KINDS else filters.kind]
    events: list[ActivityEvent] = []
    for name in wanted:
        events.extend(loaders[name]())
    return events


# --- visibility, filters, order -----------------------------------------------------------------------------


def _visible(event: ActivityEvent, viewer: Viewer) -> ActivityEvent | None:
    """The event as ``viewer`` may see it, or None (U-09, the P24 visibility defaults)."""
    if event.kind in ACCESS_KINDS and not viewer.admin:
        return None
    update: dict[str, object] = {}
    if viewer.projects is not None:
        ids = {p.project_id for p in event.projects}
        mine = ids & viewer.projects
        if not mine:
            return None  # another project's, installation-wide or project unknown
        if mine != ids:  # shared with a project the caller cannot read: no names, no free text
            update["projects"] = [p for p in event.projects if p.project_id in mine]
            update["detail"] = None
    if event.kind == "agent" and not viewer.admin and event.token_id != viewer.token_id:
        update.update(
            actor=OTHER_AGENT,
            token_id=None,
            calls=[
                c.model_copy(
                    update={
                        "summary": _ident(c.tool) or "unknown tool",
                        "arguments": None,
                        "error": None,
                        "duration_ms": None,
                        "row_count": None,
                    }
                )
                for c in event.calls
            ],
        )
    return event.model_copy(update=update) if update else event


def stored_matchers(vault: Vault | None) -> tuple[Redactor, ...]:
    """A matcher for every stored credential, whole values and each field of a connection's credential
    (P24.15): free text saved before the reject routes screened it is masked from the vault itself, not only
    from the values this process happened to open. No vault (the server is starting): none."""
    return () if vault is None else (vault_matcher(vault),)


def scrub(text: str | None, matchers: Iterable[Redactor] = ()) -> str | None:
    """``text`` with every value the process redactor and ``matchers`` know and every credential shape
    masked (P24 r1, P24.15)."""
    if text is None:
        return None
    text = REDACTOR.redact(text)
    for matcher in matchers:
        text = matcher.redact(text)
    for shape in secret_shapes():
        text = shape.sub(REDACTED, text)
    return text


def _scrubbed(event: ActivityEvent, matchers: tuple[Redactor, ...] = ()) -> ActivityEvent:
    if event.detail is None:
        return event
    clean = scrub(event.detail, matchers)
    return event if clean == event.detail else event.model_copy(update={"detail": clean})


def _matches(event: ActivityEvent, filters: ActivityFilters) -> bool:
    if filters.kind is not None and event.kind != filters.kind:
        return False
    if filters.actor is not None and event.actor_kind != filters.actor:
        return False
    if filters.project is not None and filters.project not in {p.project_id for p in event.projects}:
        return False
    if filters.since is not None and event.at < _iso(filters.since):
        return False
    return not (filters.until is not None and event.at > _iso(filters.until))


def _key(event: ActivityEvent) -> tuple[str, str]:
    return event.at, event.event_id


def encode_cursor(event: ActivityEvent) -> str:
    raw = json.dumps([event.at, event.event_id], separators=(",", ":")).encode("utf-8")
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def decode_cursor(cursor: str) -> tuple[str, str]:
    try:
        raw = base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4))
        at, event_id = json.loads(raw)
    except (binascii.Error, ValueError, TypeError) as exc:
        raise ActivityCursorError("unknown cursor: pass a next_cursor this stream gave out") from exc
    if not isinstance(at, str) or not isinstance(event_id, str):
        raise ActivityCursorError("unknown cursor: pass a next_cursor this stream gave out")
    return at, event_id


def activity_events(
    engine: Engine,
    viewer: Viewer = PANEL,
    filters: ActivityFilters | None = None,
    cursor: str | None = None,
    *,
    matchers: Iterable[Redactor] = (),
) -> Iterator[ActivityEvent]:
    """Every event ``viewer`` may see that matches ``filters``, newest first, after ``cursor``; free text is
    masked by the process redactor, ``matchers`` (:func:`stored_matchers`) and the credential shapes.

    A cursor names the last event of a page by its time and ID, not by its row, so a page after a deleted
    row continues from the next one.
    """
    filters = filters or ActivityFilters()
    after = decode_cursor(cursor) if cursor is not None else None
    matchers = tuple(matchers)
    look = _lookup(engine)
    if viewer.token_id is not None and look.is_helper(viewer.token_id):
        # P24.80: a helper token sees every local-agent session as its own, not only its own token's calls
        viewer = replace(viewer, token_id=LOCAL_AGENT_KEY)
    shown = []
    for event in _all_events(engine, filters, look):
        seen = _visible(event, viewer)
        if seen is not None and _matches(seen, filters) and (after is None or _key(seen) < after):
            shown.append(_scrubbed(seen, matchers))
    shown.sort(key=_key, reverse=True)
    yield from shown


def activity_page(
    engine: Engine,
    viewer: Viewer = PANEL,
    filters: ActivityFilters | None = None,
    *,
    cursor: str | None = None,
    limit: int = PAGE_DEFAULT,
    matchers: Iterable[Redactor] = (),
) -> ActivityPage:
    """One page of the stream, newest first, and the cursor of the next, older page."""
    limit = max(1, min(int(limit), PAGE_MAX))
    events: list[ActivityEvent] = []
    more = False
    for event in activity_events(engine, viewer, filters, cursor, matchers=matchers):
        if len(events) == limit:
            more = True
            break
        events.append(event)
    return ActivityPage(events=events, next_cursor=encode_cursor(events[-1]) if more else None)


# --- export -------------------------------------------------------------------------------------------------

CSV_COLUMNS: Final = (
    "at", "kind", "actor_kind", "actor", "projects", "summary", "detail", "error", "first_at", "call_count"
)  # fmt: skip


def csv_cell(value: object) -> str:
    """A cell a spreadsheet shows as text: a leading ``=``, ``+``, ``-``, ``@``, tab or CR gets a ``'``."""
    text = "" if value is None else str(value)
    return "'" + text if text.startswith(FORMULA_START) else text


def _csv_row(event: ActivityEvent) -> list[str]:
    values: dict[str, object] = {
        **event.model_dump(
            include={"at", "kind", "actor_kind", "actor", "summary", "detail", "first_at", "call_count"}
        ),
        "projects": "; ".join(f"{p.name} ({p.project_id})" for p in event.projects),
        "error": "yes" if event.error else "",
    }
    return [csv_cell(values[c]) for c in CSV_COLUMNS]


def render_export(events: Iterable[ActivityEvent], export_format: ExportFormat) -> Iterator[str]:
    """CSV (one row per event, every cell text-safe) or JSON lines (one event per line), chunk by chunk."""
    if export_format == "jsonl":
        for event in events:
            yield event.model_dump_json() + "\n"
        return
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\r\n")
    writer.writerow(CSV_COLUMNS)
    yield buffer.getvalue()
    for event in events:
        buffer.seek(0)
        buffer.truncate()
        writer.writerow(_csv_row(event))
        yield buffer.getvalue()


def export_events(
    engine: Engine,
    viewer: Viewer = PANEL,
    filters: ActivityFilters | None = None,
    *,
    matchers: Iterable[Redactor] = (),
) -> Iterator[ActivityEvent]:
    """The events an export holds: every match, newest first, at most ``EXPORT_MAX``."""
    for n, event in enumerate(activity_events(engine, viewer, filters, matchers=matchers)):
        if n >= EXPORT_MAX:
            return
        yield event
