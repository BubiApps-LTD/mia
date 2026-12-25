# SPDX-License-Identifier: AGPL-3.0-only

"""Actions page endpoints (P9.04, docs/panel/panel.md#actions, docs/writes/approval-engine.md). Every route
needs a session and every change a CSRF token; this is the only place an ad-account write is approved (U-02).

- ``GET /api/actions``: proposals of every project with their project label, open ones or the history.
- ``GET /api/actions/proposals/{proposal_id}``: the review view: per action the before/after diff read from
  the platform, the guardrail results, warnings, the platform's budget semantics and the audit trail; the
  agent's rationale and evidence are untrusted text the page shows as plain text below the diff (S-08).
- ``POST /api/actions/{action_id}/approve``: one approval for one action (``ApprovalService.approve``), then
  its execution (``ApprovalService.execute``). A high-risk action (``reauthentication_required``) needs the
  password or a current TOTP code in the same request; both count toward the login rate limit.
- ``POST /api/actions/proposals/{proposal_id}/approve-all``: only for the proposal's pending actions that do
  not need re-authentication and passed every guardrail, at most 10, and only for the exact list the page
  showed expanded (``action_ids`` + ``seen``); a separate approval record per action.
- While the master switch is off, both approve routes (and the review page's approve) answer 409 before any
  re-authentication or approval: the change stays pending until ad account changes are on (P24.50).
- ``POST /api/actions/{action_id}/reject`` and ``/execute`` (an approved action whose execution was refused
  without using the approval, e.g. while another action on the entity had an unknown outcome).
- ``POST /api/actions/{action_id}/verify-manual`` and ``/dismiss-manual`` (P9.10): a ``manual_required``
  action (the platform does not allow the change over its API) is applied by the user in the platform UI
  through the review's ``manual_link``; verify reads it back (``applied`` when every changed field holds,
  else the step stays open and the read-back is audited), dismiss closes the step as ``cancelled``.
- ``POST /api/actions/{action_id}/undo``: the stored inverse of an applied action as a **new proposal**,
  which goes through the same approval flow.
- ``GET /api/actions/settings`` and ``PUT /api/actions/settings/*``: the write master switch, the enablement
  per platform and action type, the numeric limits, entity budget ceilings and account increase limits
  (``mia.actions.guardrails.GuardrailStore``; every change is audited with the panel session as actor).
"""

from collections.abc import Mapping
from datetime import UTC, datetime
from functools import partial
from typing import Annotated, Any, Final, Literal

import anyio.to_thread
from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt, model_validator
from sqlalchemy import Connection, Engine, select

from mia.actions import catalog, state_machine
from mia.actions.approval import REJECT_TEXT_REFUSED, ApprovalError, ApprovalService, RejectTextError
from mia.actions.guardrails import GuardrailError
from mia.actions.manual import MANUAL, Outcome
from mia.actions.proposals import (
    EVIDENCE_ACCESS,
    ProposalError,
    ProposalService,
    Proposer,
    latest_outcome,
)
from mia.actions.store import ActionRecord, ProposalStore
from mia.manage.guardrails import WriteSettings, write_settings
from mia.panel_api.auth import reauthenticate, require_session
from mia.panel_api.security import PASSWORD_MAX, PanelAuth, PanelSession, PasswordCheckTooLongError
from mia.state.demo import demo_connections
from mia.state.projects import ProjectSnapshot, ProjectStore
from mia.state.schema import action_proposals, mcp_tokens, oauth_clients, oauth_grants
from mia.warehouse.catalog import table_title

__all__ = [
    "APPROVE_ALL_MAX",
    "REJECT_TEXT_UNCHECKED",
    "ActionEvent",
    "ActionOutcome",
    "ActionReview",
    "approvals_of",
    "execute_outcome",
    "proposal_review",
    "refuse_panel_password",
    "router",
]

APPROVE_ALL_MAX: Final = 10
REJECT_TEXT_UNCHECKED: Final = (
    "this rejection text is too long to check for the panel password in this session: "
    "shorten it to a few words, or sign out, sign in again and reject"
)
"""P24.44: a session from before the password length was kept checks every word window of the note
against the hash, so a long note is refused until the next sign-in stores the length."""
"""Approve all covers at most this many actions (docs/writes/approval-engine.md)."""
PANEL_TOKEN: Final = "panel"  # noqa: S105 - a proposer ID, not a secret
"""The proposer of undo proposals: not an MCP token, so no agent can replay or cancel them."""
LIST_MAX: Final = 100

Session = Annotated[PanelSession, Depends(require_session)]


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


# --- review ----------------------------------------------------------------------------------------------


class GuardrailCheck(_Body):
    rule: str
    limit: str
    value: str
    result: str


class DiffRow(_Body):
    field: str
    before: Any
    after: Any


FieldOutcome = Literal["applied", "not_applied", "not_confirmed", "unchanged"]
ReadBackCheck = Literal["read_back", "staleness"]
OutcomeKind = Literal["not_confirmed", "guardrail"]


class EntityChangedSince(_Body):
    """A later MIA action applied on the same connection and entity after this action's live read (P24.88).
    Read from MIA's own records only: a change made outside MIA is not detected."""

    action_id: str
    action_type: str
    applied_at: str
    """UTC ISO time of the applied event."""


class ReadBackField(_Body):
    field: str
    expected: Any
    """The value MIA sent (or the user was asked to apply) for this field."""
    live: Any
    """The value the platform reported for it at ``read_at`` (platform data, plain text, S-08)."""
    held: bool
    """The engine's equality check: the live value is the expected one."""
    outcome: FieldOutcome | None = None
    """The engine's verdict for the field (P24.49): ``applied`` (a changed field that holds),
    ``not_applied`` (the live value is not the expected one), ``not_confirmed`` (it holds only through a
    moved dependency such as a campaign budget) or ``unchanged`` (a dependency kept as it was)."""


class ReadBack(_Body):
    read_at: str
    check: ReadBackCheck = "read_back"
    """``read_back``: read after a send, a reconciliation or a manual verification; ``staleness``: the live
    read that found a touched field changed on the platform before anything was sent (P24.49): ``expected``
    is then the value read at proposal time."""
    fields: list[ReadBackField]
    """Every field of the change MIA checked, the moved dependencies (e.g. ``budget_resource``) included."""


class ActionEvent(_Body):
    action_id: str
    at: str
    from_status: str | None
    to_status: str
    actor: str
    detail: str | None
    reason_code: catalog.RejectCode | None = None
    """A rejection's code (P24.12); ``None`` for other events and older rejections."""
    read_back: ReadBack | None = None
    """What MIA read back on this event (P24.28); ``None`` for other events and events written before."""


class ActionReview(_Body):
    action_id: str
    seq: int
    source: str
    connection_id: str
    connection_name: str | None
    entity: str
    entity_kind: str
    campaign_id: str
    action_type: str
    params: dict[str, Any]
    status: str
    updated_at: str
    diff: list[DiffRow]
    """Read from the platform at proposal time: the touched fields before and after."""
    before: dict[str, Any]
    inverse: dict[str, Any]
    warnings: list[str]
    live_read_at: str
    guardrails: list[GuardrailCheck]
    reauthentication_required: bool
    approve_all_eligible: bool
    """Pending, no re-authentication needed and every guardrail passed."""
    undo_available: bool
    platform_notes: list[str]
    """The platform's budget semantics for a budget change (e.g. Google's average daily budget)."""
    manual_link: str | None = None
    """For a ``manual_required`` action: the entity's page in the platform UI (P9.10)."""
    reject_reason_code: catalog.RejectCode | None = None
    """A rejected action: the code picked in the panel (P24.12); ``None`` otherwise or for old rejections."""
    reject_reason: str | None = None
    """A rejected action: the free text given with the code (plain text)."""
    outcome_kind: OutcomeKind | None = None
    """From the newest event (P24.49): ``not_confirmed`` when a read-back confirmed no field because a
    dependency moved, ``guardrail`` when a guardrail refused it before anything was sent; else null."""
    entity_changed_since: EntityChangedSince | None = None
    """Pending approval only (P24.88): this project's newest other MIA action applied on the same
    connection and entity after this action's live read, so its Before value may be gone; else ``None``."""
    entity_may_have_changed: bool = False
    """Pending approval only: a later MIA change on the entity, of this project or not. Alone (with
    ``entity_changed_since`` null) it stands for another project's change, which is not named (U-09)."""
    demo_sandbox: bool = False
    """The action's connection is a ``mia demo`` ad connection (demo_connections, the PlatformSettings.demo
    rule of P24.43): an approved change is applied on MIA's demo sandbox and nothing is sent to the platform
    (P24.54)."""


class TablePull(_Body):
    """One table the evidence read: its newest pull when the evidence ran (P24.29). A source time only."""

    table: str
    title: str | None
    """The table's plain-English catalog title (P24.53, GROWTH-10); null when it is not catalogued."""
    last_pull: str | None
    """UTC ISO; null with no pull, or for a snapshot saved before MIA kept it."""
    state: Literal["pulled", "never_pulled", "not_bound"] | None
    """``pulled``, ``never_pulled`` or ``not_bound``; null for a snapshot saved before MIA kept it."""


class ProposalReview(_Body):
    proposal_id: str
    project_id: str
    project_name: str
    proposed_by: str
    """The proposing agent token's name (or the OAuth client's), "Agent" when unknown; never its ID (P24.04).
    Untrusted text the agent's owner chose (S-08)."""
    read_tables: list[str]
    """The tables the evidence queries read, once each in reading order (P24.04, J-15)."""
    read_table_pulls: list[TablePull]
    """``read_tables`` with when each was last pulled as the evidence saw it (P24.29, GROWTH-01)."""
    created_at: str
    expires_at: str
    statuses: dict[str, int]
    rationale: str
    """The agent's text: untrusted, shown as plain text below the diff (S-08)."""
    evidence: list[dict[str, Any]]
    """The evidence queries and their result snapshots (untrusted, plain text)."""
    actions: list[ActionReview]
    events: list[ActionEvent]
    notice: str
    approve_all_max: int


class ActionBrief(_Body):
    action_id: str
    source: str
    connection_id: str
    """The ad connection the action targets, so the panel names the campaign from that connection's synced
    campaigns (two platforms can share a campaign ID; P24.26)."""
    entity: str
    campaign_id: str
    """The campaign the entity belongs to, as the live read reported it at proposal time (P24.26)."""
    action_type: str
    status: str
    outcome_kind: OutcomeKind | None = None
    """As ``ActionReview.outcome_kind`` (P24.49)."""
    entity_changed_since: EntityChangedSince | None = None
    """As ``ActionReview.entity_changed_since`` (P24.88)."""
    entity_may_have_changed: bool = False
    """As ``ActionReview.entity_may_have_changed``."""
    demo_sandbox: bool = False
    """As ``ActionReview.demo_sandbox`` (P24.54)."""


class ProposalListItem(_Body):
    proposal_id: str
    project_id: str
    project_name: str
    proposed_by: str
    """As ``ProposalReview.proposed_by``."""
    created_at: str
    expires_at: str
    statuses: dict[str, int]
    actions: list[ActionBrief]


class ActionsList(_Body):
    proposals: list[ProposalListItem]
    pending_approval: int
    next_before: str | None = None
    """The next page's cursor (pass it as ``before``); ``None`` on the last page (P24.21)."""


class ActionOutcome(_Body):
    action_id: str
    status: str
    detail: str | None
    outcome_kind: OutcomeKind | None = None
    """As ``ActionReview.outcome_kind`` (P24.72): the approve answer names a moved dependency or a guardrail
    refusal the way the approval box does."""


class ApproveRequest(_Body):
    password: str | None = Field(default=None, max_length=PASSWORD_MAX)
    totp_code: str | None = Field(default=None, max_length=16)


class ApproveAllRequest(_Body):
    action_ids: list[str] = Field(min_length=1, max_length=APPROVE_ALL_MAX)
    """Exactly the actions the page listed expanded."""
    seen: StrictBool


class ApproveAllResult(_Body):
    outcomes: list[ActionOutcome]


class DismissRequest(_Body):
    reason: str | None = Field(default=None, max_length=500)


class RejectRequest(_Body):
    """P24.12: one of five codes plus optional text (``other`` needs text); the agent reads both."""

    reason_code: catalog.RejectCode
    reason: str | None = Field(default=None, max_length=catalog.REJECT_TEXT_MAX)

    @model_validator(mode="after")
    def _other_needs_text(self) -> "RejectRequest":
        if self.reason_code == catalog.REJECT_CODE_OTHER and not (self.reason or "").strip():
            raise ValueError("a rejection with the code other needs a text")
        return self


class UndoResult(_Body):
    proposal_id: str
    replayed: bool
    """The undo proposal already existed and is still waiting for approval."""


# --- settings --------------------------------------------------------------------------------------------


class MasterSwitchRequest(_Body):
    on: StrictBool


class EnablementRequest(_Body):
    platform: str = Field(max_length=40)
    action_type: str = Field(max_length=40)
    enabled: StrictBool


class LimitRequest(_Body):
    name: str = Field(max_length=60)
    value: StrictInt


class CeilingRequest(_Body):
    connection_id: str = Field(max_length=200)
    entity: str = Field(min_length=3, max_length=300)
    amount: str | None = Field(default=None, max_length=40)
    """``None`` clears the ceiling."""
    currency: str | None = Field(default=None, max_length=3)


class AccountLimitRequest(_Body):
    connection_id: str = Field(max_length=200)
    amount: str | None = Field(default=None, max_length=40)
    """``None`` clears the limit."""
    currency: str | None = Field(default=None, max_length=3)


# --- helpers ---------------------------------------------------------------------------------------------


def _engine(request: Request) -> Engine:
    engine = getattr(request.app.state, "state_engine", None)
    if not isinstance(engine, Engine):
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "the panel is starting")
    return engine


def _proposals(request: Request) -> ProposalService:
    service = getattr(request.app.state, "proposals", None)
    if not isinstance(service, ProposalService):
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "the panel is starting")
    return service


def approvals_of(request: Request) -> ApprovalService:
    """The app's approval service (the single path to the executor, U-02); 503 while the app starts."""
    service = getattr(request.app.state, "approvals", None)
    if not isinstance(service, ApprovalService):
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "the panel is starting")
    return service


def refuse_panel_password(request: Request, reason: str | None) -> None:
    """422 when a rejection note holds the panel password (P24.13): it is stored only as an Argon2id hash
    and matches no credential shape, so ``check_reject_text`` cannot see it; ``actions_get`` would return
    the note to read tokens. Checked before anything changes or a single-use link is spent."""
    auth = getattr(request.app.state, "panel_auth", None)
    text = reason.strip() if isinstance(reason, str) else ""
    if not isinstance(auth, PanelAuth) or not text:
        return
    try:
        holds = auth.text_holds_password(text)
    except PasswordCheckTooLongError:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, REJECT_TEXT_UNCHECKED) from None
    if holds:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, REJECT_TEXT_REFUSED)


def _actor(session: PanelSession) -> str:
    return f"panel:{session.session_id}"


def _project_name(snapshot: ProjectSnapshot, project_id: str) -> str:
    project = snapshot.project(project_id)
    return project.name if project is not None else project_id


def _eligible(action: Mapping[str, Any]) -> bool:
    return bool(action["approve_all_eligible"])  # mia.actions.proposals.approve_all_eligible (P17.25)


def _outcome(outcome: Outcome) -> ActionOutcome:
    return ActionOutcome(action_id=outcome.action_id, status=outcome.status, detail=outcome.detail)


AGENT: Final = "Agent"
"""The proposer of a proposal whose token is unknown (deleted from the state, or a test fixture)."""


def _agent_names(conn: Connection, ids: set[str]) -> dict[str, str]:
    """Each MCP token's or OAuth grant's name by its ID (the agent's own label: untrusted, S-08)."""
    names = {
        r.token_id: r.name
        for r in conn.execute(
            select(mcp_tokens.c.token_id, mcp_tokens.c.name).where(mcp_tokens.c.token_id.in_(ids))
        )
    }
    grants = conn.execute(
        select(oauth_grants.c.grant_id, oauth_clients.c.name)
        .join(oauth_clients, oauth_clients.c.client_id == oauth_grants.c.client_id)
        .where(oauth_grants.c.grant_id.in_(ids))
    )
    for r in grants:
        names.setdefault(r.grant_id, r.name)
    return names


def proposer_names(engine: Engine, proposal_ids: list[str]) -> dict[str, str]:
    """Each proposal's proposing agent by name: the MCP token's name or the OAuth client's (P24.04)."""
    if not proposal_ids:
        return {}
    with engine.connect() as conn:
        tokens = {
            r.proposal_id: r.token_id
            for r in conn.execute(
                select(action_proposals.c.proposal_id, action_proposals.c.token_id).where(
                    action_proposals.c.proposal_id.in_(proposal_ids)
                )
            )
        }
        names = _agent_names(conn, set(tokens.values()))
    return {pid: names.get(token, AGENT) for pid, token in tokens.items()}


def requester_name(engine: Engine, principal: str) -> str:
    """The agent that made a single-use link (``human_links.principal``) by name (P24.07, J-40): the MCP
    token's or the OAuth client's name, "Agent" when it is gone. Never the token itself."""
    with engine.connect() as conn:
        return _agent_names(conn, {principal}).get(principal, AGENT)


def read_tables(evidence: list[dict[str, Any]]) -> list[str]:
    """The tables the evidence snapshots read, once each in reading order (older snapshots carry none)."""
    seen: dict[str, None] = {}
    for item in evidence:
        tables = item.get("tables")
        if isinstance(tables, list):
            seen.update({t: None for t in tables if isinstance(t, str)})
    return list(seen)


PULL_STATES: Final = ("pulled", "never_pulled", "not_bound")


def read_table_pulls(evidence: list[dict[str, Any]]) -> list[TablePull]:
    """``read_tables`` with each table's newest ``last_pull`` over the snapshots that read it, and the state
    of that pull (P24.29). A snapshot saved before P24.29 carries no ``table_pulls``: last_pull and state null
    unless a newer snapshot of the same proposal knows them."""
    found: dict[str, TablePull] = {
        t: TablePull(table=t, title=table_title(t), last_pull=None, state=None) for t in read_tables(evidence)
    }
    for item in evidence:
        pulls = item.get("table_pulls")
        if not isinstance(pulls, list):
            continue
        for pull in pulls:
            if not isinstance(pull, dict) or pull.get("table") not in found:
                continue
            table, last, state = pull["table"], pull.get("last_pull"), pull.get("state")
            seen = found[table]
            if not isinstance(last, str):
                last = None
            if state not in PULL_STATES:
                state = None
            newer = last is not None and (seen.last_pull is None or _instant(last) > _instant(seen.last_pull))
            if newer or (seen.last_pull is None and seen.state is None):
                found[table] = TablePull(table=table, title=seen.title, last_pull=last, state=state)
    return list(found.values())


def _instant(iso: str) -> datetime:
    try:
        moment = datetime.fromisoformat(iso)
    except ValueError:
        return datetime.min.replace(tzinfo=UTC)
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


def _action(request: Request, action_id: str) -> ActionRecord:
    record = ProposalStore(_engine(request)).action(action_id)
    if record is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "unknown action")
    return record


def _kind(request: Request, action_id: str) -> OutcomeKind | None:
    """The action's ``outcome_kind`` from its newest event, as the views serve it (P24.49)."""
    store = ProposalStore(_engine(request))
    record = store.action(action_id)
    return None if record is None else latest_outcome(store, record)[1]


async def with_kind(request: Request, outcome: ActionOutcome) -> ActionOutcome:
    """An approve or execute answer with the engine's ``outcome_kind`` (P24.72): "Not confirmed" and
    "Blocked" read the same in the answer as in the approval box."""
    kind = await anyio.to_thread.run_sync(_kind, request, outcome.action_id)
    return outcome.model_copy(update={"outcome_kind": kind})


async def execute_outcome(approvals: ApprovalService, action_id: str, approval_id: str) -> ActionOutcome:
    """Execute an approval; a refusal that kept the approval unused leaves the action ``approved``."""
    try:
        return _outcome(await approvals.execute(approval_id))
    except ApprovalError as exc:
        return ActionOutcome(action_id=action_id, status="approved", detail=str(exc))


router = APIRouter(prefix="/actions", tags=["actions"], dependencies=[Depends(require_session)])


# --- list and review -------------------------------------------------------------------------------------


@router.get("", operation_id="listActions")
async def list_actions(
    request: Request,
    view: Annotated[Literal["open", "history"], Query()] = "open",
    project: Annotated[str | None, Query(max_length=200)] = None,
    limit: Annotated[int, Query(ge=1, le=LIST_MAX)] = 50,
    before: Annotated[str | None, Query(max_length=200)] = None,
) -> ActionsList:
    """Open proposals (an action waiting for approval, execution, reconciliation or manual work) or all."""
    service, engine = _proposals(request), _engine(request)
    snapshot = await anyio.to_thread.run_sync(ProjectStore(engine).snapshot)
    if project is not None and snapshot.project(project) is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "unknown project")
    statuses = sorted(state_machine.OPEN) if view == "open" else None
    try:
        listed = await anyio.to_thread.run_sync(
            service.list_proposals, Proposer(PANEL_TOKEN, None), project, statuses, limit, before
        )
    except ProposalError as exc:  # an unknown ``before`` cursor
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from None
    by = await anyio.to_thread.run_sync(
        proposer_names, engine, [p["proposal_id"] for p in listed["proposals"]]
    )
    demo = await anyio.to_thread.run_sync(demo_connections, engine)
    return ActionsList(
        proposals=[
            ProposalListItem(
                proposal_id=p["proposal_id"],
                project_id=p["project_id"],
                project_name=_project_name(snapshot, p["project_id"]),
                proposed_by=by.get(p["proposal_id"], AGENT),
                created_at=p["created_at"],
                expires_at=p["expires_at"],
                statuses=p["statuses"],
                actions=[ActionBrief(**a, demo_sandbox=a["connection_id"] in demo) for a in p["actions"]],
            )
            for p in listed["proposals"]
        ],
        pending_approval=listed["pending_approval"],
        next_before=listed["next_before"],
    )


@router.get("/proposals/{proposal_id}", operation_id="getProposalReview")
async def get_proposal(proposal_id: str, request: Request) -> ProposalReview:
    """One proposal for review: per action the platform diff, guardrails and warnings; then the rationale."""
    review = await proposal_review(request, proposal_id)
    if review is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "unknown proposal")
    return review


async def proposal_review(request: Request, proposal_id: str) -> ProposalReview | None:
    """The review view of one proposal, as the Actions page and the single-use review page (P17.27) show
    it; ``None`` for an unknown proposal."""
    view = await anyio.to_thread.run_sync(_proposals(request).review, proposal_id)
    if view is None:
        return None
    snapshot = await anyio.to_thread.run_sync(ProjectStore(_engine(request)).snapshot)
    names = {c.connection_id: c.display_name for c in snapshot.connections}
    approvals = approvals_of(request)
    links = {
        a["action_id"]: await approvals.manual_link(a["action_id"])
        for a in view["actions"]
        if a["status"] == MANUAL
    }
    by = await anyio.to_thread.run_sync(proposer_names, _engine(request), [view["proposal_id"]])
    demo = await anyio.to_thread.run_sync(demo_connections, _engine(request))
    return ProposalReview(
        proposal_id=view["proposal_id"],
        project_id=view["project_id"],
        project_name=_project_name(snapshot, view["project_id"]),
        proposed_by=by.get(view["proposal_id"], AGENT),
        read_tables=read_tables(view["evidence"]),
        read_table_pulls=read_table_pulls(view["evidence"]),
        created_at=view["created_at"],
        expires_at=view["expires_at"],
        statuses=view["statuses"],
        rationale=view["rationale"],
        evidence=[{k: v for k, v in e.items() if k != EVIDENCE_ACCESS} for e in view["evidence"]],
        actions=[
            ActionReview(
                action_id=a["action_id"],
                seq=a["seq"],
                source=a["source"],
                connection_id=a["connection_id"],
                connection_name=names.get(a["connection_id"]),
                entity=a["entity"],
                entity_kind=a["entity_kind"],
                campaign_id=a["campaign_id"],
                action_type=a["action_type"],
                params=a["params"],
                status=a["status"],
                updated_at=a["updated_at"],
                diff=[DiffRow(**d) for d in a["diff"]],
                before=a["before"],
                inverse=a["inverse"],
                warnings=a["warnings"],
                live_read_at=a["live_read_at"],
                guardrails=[GuardrailCheck(**c) for c in a["guardrails"]],
                reauthentication_required=a["reauthentication_required"],
                approve_all_eligible=_eligible(a),
                undo_available=a["undo_available"],
                platform_notes=(
                    list(catalog.PLATFORM_CONSTRAINTS.get(a["source"], ()))
                    if a["action_type"] == "set_daily_budget"
                    else []
                ),
                manual_link=links.get(a["action_id"]),
                reject_reason_code=a["reject_reason_code"],
                reject_reason=a["reject_reason"],
                outcome_kind=a["outcome_kind"],
                entity_changed_since=a["entity_changed_since"],
                entity_may_have_changed=a["entity_may_have_changed"],
                demo_sandbox=a["connection_id"] in demo,
            )
            for a in view["actions"]
        ],
        events=[ActionEvent(**e) for e in view["events"]],
        notice=view["notice"],
        approve_all_max=APPROVE_ALL_MAX,
    )


# --- approve, reject, execute, undo ----------------------------------------------------------------------


@router.post("/{action_id}/approve", operation_id="approveAction")
async def approve_action(
    action_id: str, body: ApproveRequest, session: Session, request: Request
) -> ActionOutcome:
    """Approve one action and execute it; a high-risk action needs the password or a TOTP code."""
    approvals = approvals_of(request)
    action = await anyio.to_thread.run_sync(_action, request, action_id)
    try:  # P24.50: refused before re-authentication while ad account changes are off
        await anyio.to_thread.run_sync(approvals.check_writes_on)
    except ApprovalError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from None
    reauthenticated = False
    if action.reauth_required or body.password or body.totp_code:
        reauthenticate(request, body.password, body.totp_code, both_factors=True)
        reauthenticated = True
    try:
        approval_id = await anyio.to_thread.run_sync(
            lambda: approvals.approve(
                action_id, session_id=session.session_id, reauthenticated=reauthenticated
            )
        )
    except ApprovalError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from None
    return await with_kind(request, await execute_outcome(approvals, action_id, approval_id))


@router.post("/proposals/{proposal_id}/approve-all", operation_id="approveAllActions")
async def approve_all(
    proposal_id: str, body: ApproveAllRequest, session: Session, request: Request
) -> ApproveAllResult:
    """Approve the listed low-risk actions of a proposal, one approval record each, then execute them."""
    if body.seen is not True:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "expand and review the list before approving all"
        )
    approvals = approvals_of(request)
    view = await anyio.to_thread.run_sync(_proposals(request).review, proposal_id)
    if view is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "unknown proposal")
    try:  # P24.50: nothing is approved while ad account changes are off; every change keeps waiting
        await anyio.to_thread.run_sync(approvals.check_writes_on)
    except ApprovalError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from None
    pending = [a for a in view["actions"] if a["status"] == state_machine.PENDING]
    blocked = [a for a in pending if not _eligible(a)]
    wanted = list(dict.fromkeys(body.action_ids))
    if len(wanted) != len(body.action_ids):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "an action is listed twice")
    if any(a["action_id"] in wanted for a in blocked):
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "approve all covers only actions that need no re-authentication; approve those one by one",
        )
    eligible = [a["action_id"] for a in pending if _eligible(a)]
    if len(eligible) > APPROVE_ALL_MAX:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"approve all covers at most {APPROVE_ALL_MAX} actions; approve them one by one",
        )
    if set(wanted) != set(eligible):
        raise HTTPException(
            status.HTTP_409_CONFLICT, "the list of pending actions changed; review it again before approving"
        )
    approved: list[tuple[str, str]] = []
    outcomes: list[ActionOutcome] = []
    for action_id in eligible:
        try:
            approval_id = await anyio.to_thread.run_sync(
                partial(approvals.approve, action_id, session_id=session.session_id)
            )
        except ApprovalError as exc:
            outcomes.append(ActionOutcome(action_id=action_id, status="not_approved", detail=str(exc)))
            continue
        approved.append((action_id, approval_id))
    for action_id, approval_id in approved:
        outcomes.append(await with_kind(request, await execute_outcome(approvals, action_id, approval_id)))
    order = {a: n for n, a in enumerate(eligible)}
    return ApproveAllResult(outcomes=sorted(outcomes, key=lambda o: order[o.action_id]))


@router.post("/{action_id}/reject", operation_id="rejectAction")
async def reject_action(
    action_id: str, body: RejectRequest, session: Session, request: Request
) -> ActionOutcome:
    """Reject one pending action."""
    approvals = approvals_of(request)
    await anyio.to_thread.run_sync(_action, request, action_id)
    await anyio.to_thread.run_sync(refuse_panel_password, request, body.reason)
    try:
        await anyio.to_thread.run_sync(
            lambda: approvals.reject(
                action_id, session_id=session.session_id, reason=body.reason, reason_code=body.reason_code
            )
        )
    except RejectTextError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from None
    except ApprovalError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from None
    return ActionOutcome(action_id=action_id, status="rejected", detail=None)


@router.post("/{action_id}/execute", operation_id="executeApprovedAction")
async def execute_action(action_id: str, request: Request) -> ActionOutcome:
    """Execute an approved action whose earlier execution was refused before its approval was used."""
    approvals = approvals_of(request)
    action = await anyio.to_thread.run_sync(_action, request, action_id)
    if action.status != "approved":
        raise HTTPException(status.HTTP_409_CONFLICT, f"the action is {action.status}, not waiting to run")
    approval_id = await anyio.to_thread.run_sync(approvals.approval_of, action_id)
    if approval_id is None:  # pragma: no cover - an approved action always has its approval
        raise HTTPException(status.HTTP_409_CONFLICT, "the action has no approval")
    return await with_kind(request, await execute_outcome(approvals, action_id, approval_id))


@router.post("/{action_id}/verify-manual", operation_id="verifyManualAction")
async def verify_manual(action_id: str, session: Session, request: Request) -> ActionOutcome:
    """Read back a change the user applied in the platform UI; ``applied`` when every changed field holds."""
    approvals = approvals_of(request)
    await anyio.to_thread.run_sync(_action, request, action_id)
    try:
        outcome = await approvals.verify_manual(action_id, session_id=session.session_id)
    except ApprovalError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from None
    return await with_kind(request, _outcome(outcome))


@router.post("/{action_id}/dismiss-manual", operation_id="dismissManualAction")
async def dismiss_manual(
    action_id: str, body: DismissRequest, session: Session, request: Request
) -> ActionOutcome:
    """Close a manual step the user will not apply in the platform UI (``cancelled``)."""
    approvals = approvals_of(request)
    await anyio.to_thread.run_sync(_action, request, action_id)
    try:
        outcome = await anyio.to_thread.run_sync(
            lambda: approvals.dismiss_manual(action_id, session_id=session.session_id, reason=body.reason)
        )
    except ApprovalError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from None
    return _outcome(outcome)


@router.post("/{action_id}/undo", operation_id="undoAction")
async def undo_action(action_id: str, session: Session, request: Request) -> UndoResult:
    """Propose the stored inverse of an applied action as a new proposal (the same approval flow)."""
    service = _proposals(request)
    action = await anyio.to_thread.run_sync(_action, request, action_id)
    proposer = Proposer(PANEL_TOKEN, None, by=_actor(session))
    try:
        result = await service.propose_undo(proposer, action.project_id, action_id, requested="in the panel")
    except ProposalError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from None
    return UndoResult(proposal_id=result["proposal_id"], replayed=bool(result["replayed"]))


# --- guardrail settings ----------------------------------------------------------------------------------


def _settings(request: Request) -> WriteSettings:
    getter = getattr(request.app.state, "query_worker", None)
    return write_settings(_proposals(request), getter() if callable(getter) else None)


async def _changed(request: Request, change: Any) -> WriteSettings:
    try:
        await anyio.to_thread.run_sync(change)
    except GuardrailError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from None
    return await anyio.to_thread.run_sync(_settings, request)


@router.get("/settings", operation_id="getWriteSettings")
async def get_settings(request: Request) -> WriteSettings:
    """Master switch, enablement, limits, budget ceilings and account limits, with recent changes."""
    return await anyio.to_thread.run_sync(_settings, request)


@router.put("/settings/master-switch", operation_id="setWriteMasterSwitch")
async def set_master_switch(body: MasterSwitchRequest, session: Session, request: Request) -> WriteSettings:
    """Turn every ad-account write on or off (the kill switch; off by default)."""
    rules = _proposals(request).guardrails()
    return await _changed(request, lambda: rules.set_master_switch(body.on, actor=_actor(session)))


@router.put("/settings/enablement", operation_id="setWriteEnablement")
async def set_enablement(body: EnablementRequest, session: Session, request: Request) -> WriteSettings:
    """Enable or disable one action type on one platform."""
    rules = _proposals(request).guardrails()
    return await _changed(
        request,
        lambda: rules.set_enabled(body.platform, body.action_type, body.enabled, actor=_actor(session)),
    )


@router.put("/settings/limits", operation_id="setWriteLimit")
async def set_limit(body: LimitRequest, session: Session, request: Request) -> WriteSettings:
    """Change one numeric guardrail limit within its range."""
    rules = _proposals(request).guardrails()
    return await _changed(request, lambda: rules.set_limit(body.name, body.value, actor=_actor(session)))


@router.put("/settings/budget-ceiling", operation_id="setBudgetCeiling")
async def set_budget_ceiling(body: CeilingRequest, session: Session, request: Request) -> WriteSettings:
    """Set (or clear with ``amount: null``) an entity's absolute daily budget ceiling."""
    rules = _proposals(request).guardrails()
    return await _changed(
        request,
        lambda: rules.set_budget_ceiling(
            body.connection_id, body.entity.strip(), body.amount, body.currency, actor=_actor(session)
        ),
    )


@router.put("/settings/account-limit", operation_id="setAccountIncreaseLimit")
async def set_account_limit(body: AccountLimitRequest, session: Session, request: Request) -> WriteSettings:
    """Set (or clear with ``amount: null``) an account's total daily budget increase limit."""
    rules = _proposals(request).guardrails()
    return await _changed(
        request,
        lambda: rules.set_account_limit(
            body.connection_id, body.amount, body.currency, actor=_actor(session)
        ),
    )
