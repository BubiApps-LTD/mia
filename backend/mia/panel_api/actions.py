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

import json
from collections.abc import Mapping
from functools import partial
from typing import Annotated, Any, Final, Literal

import anyio.to_thread
from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt
from sqlalchemy import Engine

from mia.actions import catalog, state_machine
from mia.actions.approval import MANUAL, ApprovalError, ApprovalService, Outcome
from mia.actions.guardrails import (
    APPLIED,
    LIMIT_DEFAULTS,
    LIMIT_RANGES,
    PERCENT_LIMITS,
    GuardrailError,
    GuardrailStore,
)
from mia.actions.proposals import EVIDENCE_ACCESS, ProposalError, ProposalService, Proposer
from mia.actions.store import ActionRecord, ProposalStore
from mia.panel_api.auth import reauthenticate, require_session
from mia.panel_api.security import PASSWORD_MAX, PanelSession
from mia.state.part_names import PartName, PartNameStore
from mia.state.projects import ProjectSnapshot, ProjectStore
from mia.supervisor import NoGeneration, QueryError

__all__ = ["APPROVE_ALL_MAX", "router"]

APPROVE_ALL_MAX: Final = 10
"""Approve all covers at most this many actions (docs/writes/approval-engine.md)."""
PANEL_TOKEN: Final = "panel"  # noqa: S105 - a proposer ID, not a secret
"""The proposer of undo proposals: not an MCP token, so no agent can replay or cancel them."""
LIST_MAX: Final = 100
EVENTS_SHOWN: Final = 50
UNDO_KEYS: Final = 100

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


class ActionEvent(_Body):
    action_id: str
    at: str
    from_status: str | None
    to_status: str
    actor: str
    detail: str | None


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


class ProposalReview(_Body):
    proposal_id: str
    project_id: str
    project_name: str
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
    entity: str
    action_type: str
    status: str


class ProposalListItem(_Body):
    proposal_id: str
    project_id: str
    project_name: str
    created_at: str
    expires_at: str
    statuses: dict[str, int]
    actions: list[ActionBrief]


class ActionsList(_Body):
    proposals: list[ProposalListItem]
    pending_approval: int


class ActionOutcome(_Body):
    action_id: str
    status: str
    detail: str | None


class ApproveRequest(_Body):
    password: str | None = Field(default=None, max_length=PASSWORD_MAX)
    totp_code: str | None = Field(default=None, max_length=16)


class ApproveAllRequest(_Body):
    action_ids: list[str] = Field(min_length=1, max_length=APPROVE_ALL_MAX)
    """Exactly the actions the page listed expanded."""
    seen: StrictBool


class ApproveAllResult(_Body):
    outcomes: list[ActionOutcome]


class RejectRequest(_Body):
    reason: str | None = Field(default=None, max_length=500)


class UndoResult(_Body):
    proposal_id: str
    replayed: bool
    """The undo proposal already existed and is still waiting for approval."""


# --- settings --------------------------------------------------------------------------------------------


class BudgetAmount(_Body):
    amount: str
    currency: str


class ActionToggle(_Body):
    action_type: str
    entity_kinds: list[str]
    description: str
    supported: bool
    """A write spec for this platform exists in this version."""
    enabled: bool


class CampaignChoice(_Body):
    campaign_id: str
    name: str | None
    """The campaign name the network reported (untrusted text, S-08); ``None`` when it reports none."""


class AccountInfo(_Body):
    connection_id: str
    display_name: str
    daily_budget_increase_limit: BudgetAmount | None
    account_id: str | None = None
    """The ad account this connection reads (its discovered or assigned ``ad_account``), if known (P13.26)."""
    account_name: str | None = None
    """The account name the source reported at the last discovery (untrusted text, S-08)."""
    campaigns: list[CampaignChoice] = []
    """The account's synced campaigns from the published generation (empty before the first sync)."""


class PlatformSettings(_Body):
    platform: str
    constraints: list[str]
    actions: list[ActionToggle]
    accounts: list[AccountInfo]


class LimitInfo(_Body):
    name: str
    value: int
    default: int
    min: int
    max: int
    percent: bool


class CeilingInfo(_Body):
    connection_id: str
    entity: str
    amount: str
    currency: str


class SettingEvent(_Body):
    at: str
    actor: str
    setting: str
    value: str
    """The new value as JSON text."""


class WriteSettings(_Body):
    master_switch: bool
    platforms: list[PlatformSettings]
    limits: list[LimitInfo]
    ceilings: list[CeilingInfo]
    events: list[SettingEvent]
    """The newest changes first."""
    reauthentication: str
    notice: str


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


def _approvals(request: Request) -> ApprovalService:
    service = getattr(request.app.state, "approvals", None)
    if not isinstance(service, ApprovalService):
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "the panel is starting")
    return service


def _actor(session: PanelSession) -> str:
    return f"panel:{session.session_id}"


def _project_name(snapshot: ProjectSnapshot, project_id: str) -> str:
    project = snapshot.project(project_id)
    return project.name if project is not None else project_id


def _eligible(action: Mapping[str, Any]) -> bool:
    return (
        action["status"] == state_machine.PENDING
        and not action["reauthentication_required"]
        and all(c.get("result") == "pass" for c in action["guardrails"])
    )


def _outcome(outcome: Outcome) -> ActionOutcome:
    return ActionOutcome(action_id=outcome.action_id, status=outcome.status, detail=outcome.detail)


def _action(request: Request, action_id: str) -> ActionRecord:
    record = ProposalStore(_engine(request)).action(action_id)
    if record is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "unknown action")
    return record


async def _execute(approvals: ApprovalService, action_id: str, approval_id: str) -> ActionOutcome:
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
) -> ActionsList:
    """Open proposals (an action waiting for approval, execution, reconciliation or manual work) or all."""
    service, engine = _proposals(request), _engine(request)
    snapshot = await anyio.to_thread.run_sync(ProjectStore(engine).snapshot)
    if project is not None and snapshot.project(project) is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "unknown project")
    statuses = sorted(state_machine.OPEN) if view == "open" else None
    try:
        listed = await anyio.to_thread.run_sync(
            service.list_proposals, Proposer(PANEL_TOKEN, None), project, statuses, limit
        )
    except ProposalError as exc:  # pragma: no cover - the query parameters are validated above
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from None
    return ActionsList(
        proposals=[
            ProposalListItem(
                proposal_id=p["proposal_id"],
                project_id=p["project_id"],
                project_name=_project_name(snapshot, p["project_id"]),
                created_at=p["created_at"],
                expires_at=p["expires_at"],
                statuses=p["statuses"],
                actions=[ActionBrief(**a) for a in p["actions"]],
            )
            for p in listed["proposals"]
        ],
        pending_approval=listed["pending_approval"],
    )


@router.get("/proposals/{proposal_id}", operation_id="getProposalReview")
async def get_proposal(proposal_id: str, request: Request) -> ProposalReview:
    """One proposal for review: per action the platform diff, guardrails and warnings; then the rationale."""
    view = await anyio.to_thread.run_sync(_proposals(request).review, proposal_id)
    if view is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "unknown proposal")
    snapshot = await anyio.to_thread.run_sync(ProjectStore(_engine(request)).snapshot)
    names = {c.connection_id: c.display_name for c in snapshot.connections}
    approvals = _approvals(request)
    links = {
        a["action_id"]: await approvals.manual_link(a["action_id"])
        for a in view["actions"]
        if a["status"] == MANUAL
    }
    return ProposalReview(
        proposal_id=view["proposal_id"],
        project_id=view["project_id"],
        project_name=_project_name(snapshot, view["project_id"]),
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
                undo_available=a["status"] in APPLIED and bool(a["inverse"]),
                platform_notes=(
                    list(catalog.PLATFORM_CONSTRAINTS.get(a["source"], ()))
                    if a["action_type"] == "set_daily_budget"
                    else []
                ),
                manual_link=links.get(a["action_id"]),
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
    approvals = _approvals(request)
    action = await anyio.to_thread.run_sync(_action, request, action_id)
    reauthenticated = False
    if action.reauth_required or body.password or body.totp_code:
        reauthenticate(request, body.password, body.totp_code)
        reauthenticated = True
    try:
        approval_id = await anyio.to_thread.run_sync(
            lambda: approvals.approve(
                action_id, session_id=session.session_id, reauthenticated=reauthenticated
            )
        )
    except ApprovalError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from None
    return await _execute(approvals, action_id, approval_id)


@router.post("/proposals/{proposal_id}/approve-all", operation_id="approveAllActions")
async def approve_all(
    proposal_id: str, body: ApproveAllRequest, session: Session, request: Request
) -> ApproveAllResult:
    """Approve the listed low-risk actions of a proposal, one approval record each, then execute them."""
    if body.seen is not True:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "expand and review the list before approving all"
        )
    approvals = _approvals(request)
    view = await anyio.to_thread.run_sync(_proposals(request).review, proposal_id)
    if view is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "unknown proposal")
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
        outcomes.append(await _execute(approvals, action_id, approval_id))
    order = {a: n for n, a in enumerate(eligible)}
    return ApproveAllResult(outcomes=sorted(outcomes, key=lambda o: order[o.action_id]))


@router.post("/{action_id}/reject", operation_id="rejectAction")
async def reject_action(
    action_id: str, body: RejectRequest, session: Session, request: Request
) -> ActionOutcome:
    """Reject one pending action."""
    approvals = _approvals(request)
    await anyio.to_thread.run_sync(_action, request, action_id)
    try:
        await anyio.to_thread.run_sync(
            lambda: approvals.reject(action_id, session_id=session.session_id, reason=body.reason)
        )
    except ApprovalError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from None
    return ActionOutcome(action_id=action_id, status="rejected", detail=None)


@router.post("/{action_id}/execute", operation_id="executeApprovedAction")
async def execute_action(action_id: str, request: Request) -> ActionOutcome:
    """Execute an approved action whose earlier execution was refused before its approval was used."""
    approvals = _approvals(request)
    action = await anyio.to_thread.run_sync(_action, request, action_id)
    if action.status != "approved":
        raise HTTPException(status.HTTP_409_CONFLICT, f"the action is {action.status}, not waiting to run")
    approval_id = await anyio.to_thread.run_sync(approvals.approval_of, action_id)
    if approval_id is None:  # pragma: no cover - an approved action always has its approval
        raise HTTPException(status.HTTP_409_CONFLICT, "the action has no approval")
    return await _execute(approvals, action_id, approval_id)


@router.post("/{action_id}/verify-manual", operation_id="verifyManualAction")
async def verify_manual(action_id: str, session: Session, request: Request) -> ActionOutcome:
    """Read back a change the user applied in the platform UI; ``applied`` when every changed field holds."""
    approvals = _approvals(request)
    await anyio.to_thread.run_sync(_action, request, action_id)
    try:
        outcome = await approvals.verify_manual(action_id, session_id=session.session_id)
    except ApprovalError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from None
    return _outcome(outcome)


@router.post("/{action_id}/dismiss-manual", operation_id="dismissManualAction")
async def dismiss_manual(
    action_id: str, body: RejectRequest, session: Session, request: Request
) -> ActionOutcome:
    """Close a manual step the user will not apply in the platform UI (``cancelled``)."""
    approvals = _approvals(request)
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
    if action.status not in APPLIED or not action.inverse:
        raise HTTPException(status.HTTP_409_CONFLICT, f"the action is {action.status}; only an applied one")
    proposer = Proposer(PANEL_TOKEN, None, by=_actor(session))
    key = await anyio.to_thread.run_sync(_undo_key, service, ProposalStore(_engine(request)), action)
    rationale = (
        f"Undo of action {action.action_id} ({action.action_type} on {action.entity}), requested in the "
        f"panel: back to the values read before it. {catalog.UNDO_NOTICE}"
    )
    try:
        undo = await service.undo_input(action)
        result = await service.propose(proposer, action.project_id, [undo], rationale, idempotency_key=key)
    except ProposalError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from None
    return UndoResult(proposal_id=result["proposal_id"], replayed=bool(result["replayed"]))


def _undo_key(service: ProposalService, store: ProposalStore, action: ActionRecord) -> str:
    """The idempotency key of the undo: the still-pending earlier undo is replayed, else a fresh key."""
    service.expire_due()
    for n in range(1, UNDO_KEYS + 1):
        key = f"undo:{action.action_id}:{n}"
        found = store.by_idempotency_key(PANEL_TOKEN, action.project_id, key)
        if found is None:
            return key
        record = store.get(found)
        if record is not None and any(a.status == state_machine.PENDING for a in record.actions):
            return key
    raise HTTPException(status.HTTP_409_CONFLICT, "this action was undone too many times")


# --- guardrail settings ----------------------------------------------------------------------------------


CAMPAIGNS_PAGE: Final = 5_000
"""Rows per page of the campaign read; a full page reads the next one."""
CAMPAIGN_PAGES: Final = 20
"""Pages read per platform at most (100,000 campaigns), so one huge account cannot stall the settings page."""


def _campaigns_sql(platform: str, offset: int) -> str:
    """One page of one platform's synced campaigns (P13.30): fixed SQL, the platform from the catalog and an
    integer offset, never user text; read through the query worker on the published generation (T-01).

    Paged per platform so a platform with a full page (5,000 Apple Ads campaigns) never hides another
    platform's campaigns, and a full page reads the next one so a later account of the same platform is
    listed too. ``LIMIT`` is one past the page so the worker's ``truncated`` says whether a next page exists.
    """
    if platform not in catalog.PLATFORMS or offset < 0:
        raise ValueError(f"no campaign read for {platform!r} at {offset}")
    return (
        "SELECT platform, account_id, campaign_id, name FROM core.ad_campaigns "  # noqa: S608 - catalog name
        f"WHERE platform = '{platform}' ORDER BY platform, account_id, name, campaign_id "
        f"LIMIT {CAMPAIGNS_PAGE + 1} OFFSET {int(offset)}"
    )


def _synced_campaigns(request: Request) -> dict[tuple[str, str], list[CampaignChoice]]:
    """``(platform, account_id) -> campaigns`` of the published generation; empty before the first sync.

    Every platform is read page by page until a page is not full (at most ``CAMPAIGN_PAGES``). When a new
    generation is published between two pages the read starts over once, so one answer never mixes two
    generations; if it moves again the platform lists the pages read before the move.
    """
    getter = getattr(request.app.state, "query_worker", None)
    worker = getter() if callable(getter) else None
    if worker is None:
        return {}
    found: dict[tuple[str, str], list[CampaignChoice]] = {}
    for platform in catalog.PLATFORMS:
        try:
            rows = _platform_campaigns(worker, platform)
        except (NoGeneration, QueryError):
            return {}  # no generation yet, or the table is not built: the panel says campaigns appear later
        for account, campaign, name in rows:
            found.setdefault((platform, account), []).append(CampaignChoice(campaign_id=campaign, name=name))
    return found


def _platform_campaigns(worker: Any, platform: str) -> list[tuple[str, str, str | None]]:
    """``(account_id, campaign_id, name)`` of one platform, read page by page (see ``_synced_campaigns``)."""
    for _attempt in range(2):
        rows: list[tuple[str, str, str | None]] = []
        generation = None
        moved = False
        for page in range(CAMPAIGN_PAGES):
            result = worker.query(
                _campaigns_sql(platform, page * CAMPAIGNS_PAGE),
                timeout=30.0,
                max_rows=CAMPAIGNS_PAGE,
                interrupt_after=15.0,
            )
            if generation is None:
                generation = result.generation
            elif result.generation != generation:
                moved = True
                break
            for _platform, account, campaign, name in result.rows:
                if account is None or campaign is None:
                    continue
                rows.append((str(account), str(campaign), None if name is None else str(name)))
            if not result.truncated:
                break
        if not moved:
            return rows
    return rows


def _account_of(
    snapshot: ProjectSnapshot,
    names: Mapping[tuple[str, str, str], PartName],
    campaigns: Mapping[tuple[str, str], list[CampaignChoice]],
    source: str,
    connection_id: str,
) -> str | None:
    """The ad account a connection reads now (P13 review r1), in this order:

    1. an assigned ``ad_account`` (the newest discovered first when several are assigned);
    2. the synced account of the campaigns assigned through this connection;
    3. the newest discovered ``ad_account`` (an old discovery after a credential change stays behind);
    4. the platform's only synced account when this is the platform's only connection.
    """

    def discovered_at(value: str) -> str:
        named = names.get((connection_id, "ad_account", value))
        return named.updated_at if named is not None else ""

    mine = [b for b in snapshot.bindings if b.connection_id == connection_id]
    bound = {b.selector_value for b in mine if b.selector_type == "ad_account"}
    if bound:
        return max(sorted(bound), key=discovered_at)  # the first ID among equally new ones
    bound_campaigns = {b.selector_value for b in mine if b.selector_type == "campaign"}
    holding = sorted(
        account
        for (platform, account), listed in campaigns.items()
        if platform == source and any(c.campaign_id in bound_campaigns for c in listed)
    )
    if holding:
        return holding[0]
    discovered = [v for (c, t, v) in names if c == connection_id and t == "ad_account"]
    if discovered:
        return max(sorted(discovered), key=discovered_at)
    synced = [account for (platform, account) in campaigns if platform == source]
    alone = sum(1 for c in snapshot.connections if c.source == source) == 1
    return synced[0] if alone and len(synced) == 1 else None


def _settings(request: Request) -> WriteSettings:
    service, engine = _proposals(request), _engine(request)
    rules = service.guardrails().settings()
    snapshot = ProjectStore(engine).snapshot()
    names = PartNameStore(engine).all()
    campaigns = _synced_campaigns(request)
    platforms = []
    for source in catalog.PLATFORMS:
        actions = [
            ActionToggle(
                action_type=t,
                entity_kinds=list(catalog.entity_kinds(t, source)),
                description=catalog.ACTION_DESCRIPTIONS[t],
                supported=service.supports(source, t),
                enabled=(source, t) in rules.enabled,
            )
            for t in catalog.ACTION_TYPES
            if catalog.entity_kinds(t, source)
        ]
        accounts = [
            AccountInfo(
                connection_id=c.connection_id,
                display_name=c.display_name,
                daily_budget_increase_limit=(
                    BudgetAmount(
                        amount=str(rules.account_limits[c.connection_id].amount),
                        currency=rules.account_limits[c.connection_id].currency,
                    )
                    if c.connection_id in rules.account_limits
                    else None
                ),
                account_id=account,
                account_name=(
                    named.name
                    if account is not None and (named := names.get((c.connection_id, "ad_account", account)))
                    else None
                ),
                campaigns=campaigns.get((source, account), []) if account is not None else [],
            )
            for c in sorted(snapshot.connections, key=lambda c: (c.display_name, c.connection_id))
            if c.source == source
            for account in (_account_of(snapshot, names, campaigns, source, c.connection_id),)
        ]
        platforms.append(
            PlatformSettings(
                platform=source,
                constraints=list(catalog.PLATFORM_CONSTRAINTS[source]),
                actions=actions,
                accounts=accounts,
            )
        )
    events = GuardrailStore(engine).events()[-EVENTS_SHOWN:]
    return WriteSettings(
        master_switch=rules.master_switch,
        platforms=platforms,
        limits=[
            LimitInfo(
                name=name,
                value=rules.limits[name],
                default=default,
                min=LIMIT_RANGES[name][0],
                max=LIMIT_RANGES[name][1],
                percent=name in PERCENT_LIMITS,
            )
            for name, default in LIMIT_DEFAULTS.items()
        ],
        ceilings=[
            CeilingInfo(connection_id=c, entity=e, amount=str(limit.amount), currency=limit.currency)
            for (c, e), limit in sorted(rules.ceilings.items())
        ],
        events=[
            SettingEvent(
                at=e["at"],
                actor=e["actor"],
                setting=e["setting"],
                value=json.dumps(e["value"], sort_keys=True),
            )
            for e in reversed(events)
        ],
        reauthentication=dict(catalog.GUARDRAIL_DEFAULTS)["reauthentication"],
        notice=catalog.UNDO_NOTICE,
    )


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
