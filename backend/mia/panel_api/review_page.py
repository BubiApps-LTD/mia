# SPDX-License-Identifier: AGPL-3.0-only

"""The single-use page where the human reviews one action an agent proposed (P17.27, ADR-0044, M31 option 1).

MCP ``actions_review_link`` never approves or executes (U-02). It makes a ``review`` link bound to one pending
action, its payload digest, the project and the agent's token, and asks the human to open
``/review/<link>``. Here, and only after the panel sign-in and a fresh re-authentication, the human approves
the action through the same ``ApprovalService.approve`` the Actions page uses (an HMAC-signed, single-use
approval bound to the digest), and MIA executes it on the existing path with every check of S-05. The agent
learns only the outcome.

- ``GET /review/{link_id}``: the page shell, public (``auth.PUBLIC_ROUTES``): the panel SPA's ``index.html``
  (a plain notice when the panel is not built). It carries nothing of the link or the action. The SPA signs
  the human in first: the link alone shows and approves nothing (URL elicitation is not authorization).
- ``GET /api/review/{link_id}``: behind ``require_session``. The one action as the panel's review shows it
  (the platform diff, guardrails, warnings, budget semantics), the proposal's rationale and evidence (written
  by the agent: untrusted, S-08) and the action's audit trail. A link whose action is no longer waiting, or
  whose payload changed since the link was made, is a 409.
- ``POST /api/review/{link_id}``: behind ``require_session`` with the CSRF header. ``approve`` always calls
  ``reauthenticate`` (password or TOTP, rate-limited) first, whatever the action's risk; ``reject`` needs no
  re-authentication. The link is used up by a compare-and-set before the decision (a second use is a 404),
  then ``approve(..., reauthenticated=True, review_digest=...)`` and the execute path run, and the outcome
  the agent may learn (``approved_and_applied``, ``rejected`` or ``failed`` with a redacted reason) is
  recorded on the link. There is no approve-all from a link.

Every answer carries ``Cache-Control: no-store`` and ``Referrer-Policy: no-referrer``. An unknown, used or
expired link is one 404, so the page never says which.
"""

import hmac
from typing import Annotated, Final, Literal

import anyio.to_thread
from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi import Path as PathParam
from pydantic import BaseModel, ConfigDict, Field, model_validator
from starlette.responses import Response as StarletteResponse

from mia.actions import catalog, state_machine
from mia.actions.approval import WRITES_OFF, ApprovalError, RejectTextError
from mia.actions.proposals import latest_outcome
from mia.actions.store import ActionRecord, ProposalStore
from mia.panel_api.actions import (
    ActionEvent,
    ActionReview,
    OutcomeKind,
    ReadBack,
    TablePull,
    approvals_of,
    execute_outcome,
    proposal_review,
    refuse_panel_password,
    requester_name,
)
from mia.panel_api.auth import reauthenticate, require_session
from mia.panel_api.connect_page import CONNECT_HEADERS, connect_shell
from mia.panel_api.connections import panel_now, state_engine
from mia.panel_api.security import PASSWORD_MAX, PanelSession
from mia.state.human_links import HumanLink, HumanLinkStore

__all__ = ["REVIEW_HEADERS", "router", "shell_router"]

REVIEW_HEADERS: Final = CONNECT_HEADERS
PURPOSE: Final = "review"
APPLIED: Final = frozenset({"applied", "reconciled_applied"})
_GONE: Final = "this link is unknown, used or expired; ask your agent for a new one"
_CHANGED: Final = "the action changed after this link was made; nothing was approved. Ask your agent again"
_NOT_WAITING: Final = "the action is {status}, no longer waiting for approval; nothing was approved"

LinkId = Annotated[str, PathParam(min_length=16, max_length=128, pattern=r"^[A-Za-z0-9_-]+$")]
Session = Annotated[PanelSession, Depends(require_session)]


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ReviewForm(_Body):
    """The one action the agent asks the human to decide on, as the panel's review shows it."""

    project_id: str
    project_name: str
    proposal_id: str
    action: ActionReview
    rationale: str
    """Written by the agent: untrusted, shown as plain text below the change (S-08)."""
    evidence: list[dict[str, object]]
    """The agent's evidence queries and their result snapshots: untrusted, plain text."""
    events: list[ActionEvent]
    notice: str
    reauthentication_required: bool
    """Always true: an approval from a link needs the password or a TOTP code every time (ADR-0044)."""
    untrusted: list[str]
    expires_at: str
    requester: str
    """P24.07 (J-40): the agent that made the link, by its token's or OAuth client's name (untrusted)."""
    proposed_by: str
    """P24.07 (J-15): the trail's start, as the Approvals inbox shows it: who proposed it, when, and which
    tables the evidence read."""
    created_at: str
    read_tables: list[str]
    read_table_pulls: list[TablePull]
    """P24.29: when each table the evidence read was last pulled, as the Approvals inbox shows it."""


class ReviewDecision(_Body):
    decision: Literal["approve", "reject"]
    password: str | None = Field(default=None, max_length=PASSWORD_MAX)
    totp_code: str | None = Field(default=None, max_length=16)
    reason: str | None = Field(default=None, max_length=500)
    """A rejection's reason, kept in the action's audit trail."""
    reason_code: catalog.RejectCode | None = None
    """A rejection's code (P24.12), kept with the reason on the audit event the agent reads; a rejection
    needs one, as in the panel (P24 review r1)."""

    @model_validator(mode="after")
    def _other_needs_text(self) -> "ReviewDecision":
        if self.decision == "reject" and self.reason_code is None:
            raise ValueError("a rejection needs a reason code")
        if self.reason_code == catalog.REJECT_CODE_OTHER and not (self.reason or "").strip():
            raise ValueError("a rejection with the code other needs a text")
        return self


class ReviewOutcome(_Body):
    action_id: str
    outcome: Literal["approved_and_applied", "rejected", "failed"]
    """What the agent learns as well."""
    status: str
    detail: str | None
    read_back: ReadBack | None = None
    """What MIA read back after the send (P24.49): per field the value sent, the live value and the
    engine's outcome; null for a rejection or when nothing was read back."""
    outcome_kind: OutcomeKind | None = None
    """As ``ActionReview.outcome_kind``: ``not_confirmed`` or ``guardrail``; null otherwise."""


shell_router = APIRouter(tags=["review"])


@shell_router.get("/review/{link_id}", operation_id="reviewPageShell", response_model=None)
async def review_shell(link_id: LinkId, request: Request) -> StarletteResponse:
    """The page shell: the panel SPA, which signs the human in before it asks for the action."""
    return await connect_shell(link_id, request)


router = APIRouter(prefix="/review", tags=["review"], dependencies=[Depends(require_session)])


def _open(request: Request, link_id: str) -> tuple[HumanLink, ActionRecord]:
    """The live link and its action, still waiting and with the payload the link was made for."""
    link = HumanLinkStore(state_engine(request)).live(link_id, purpose=PURPOSE, now=panel_now(request))
    if link is None or link.subject is None or link.payload_digest is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, _GONE)
    action = ProposalStore(state_engine(request)).action(link.subject)
    if action is None or action.project_id != link.project_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, _GONE)
    if not (
        hmac.compare_digest(action.payload_digest, link.payload_digest)
        and hmac.compare_digest(action.digest(), link.payload_digest)
    ):
        raise HTTPException(status.HTTP_409_CONFLICT, _CHANGED)
    if action.status != state_machine.PENDING:
        raise HTTPException(status.HTTP_409_CONFLICT, _NOT_WAITING.format(status=action.status))
    return link, action


@router.get("/{link_id}", operation_id="getReviewForm")
async def review_form(link_id: LinkId, request: Request, response: Response) -> ReviewForm:
    """The one action the agent asks about; the link is checked, not used up."""
    response.headers.update(REVIEW_HEADERS)
    link, action = await anyio.to_thread.run_sync(_open, request, link_id)
    review = await proposal_review(request, action.proposal_id)
    shown = (
        None if review is None else next((a for a in review.actions if a.action_id == action.action_id), None)
    )
    if review is None or shown is None:  # pragma: no cover - the action was read above
        raise HTTPException(status.HTTP_404_NOT_FOUND, _GONE)
    return ReviewForm(
        project_id=review.project_id,
        project_name=review.project_name,
        proposal_id=review.proposal_id,
        action=shown,
        rationale=review.rationale,
        evidence=review.evidence,
        events=[e for e in review.events if e.action_id == action.action_id],
        notice=review.notice,
        reauthentication_required=True,
        untrusted=["rationale", "evidence", "requester", "proposed_by"],
        expires_at=link.expires_at,
        requester=await anyio.to_thread.run_sync(requester_name, state_engine(request), link.principal),
        proposed_by=review.proposed_by,
        created_at=review.created_at,
        read_tables=review.read_tables,
        read_table_pulls=review.read_table_pulls,
    )


def _use(request: Request, link_id: str) -> None:
    """Use the link up (compare-and-set): a second decision from the same link is a 404."""
    if (
        HumanLinkStore(state_engine(request)).consume(link_id, purpose=PURPOSE, now=panel_now(request))
        is None
    ):
        raise HTTPException(status.HTTP_404_NOT_FOUND, _GONE)


def _release(request: Request, link_id: str) -> None:
    HumanLinkStore(state_engine(request)).release(link_id, purpose=PURPOSE)


def _record(request: Request, link_id: str, outcome: str, reason: str | None = None) -> None:
    HumanLinkStore(state_engine(request)).record_outcome(link_id, outcome, reason=reason)


@router.post("/{link_id}", operation_id="submitReviewDecision")
async def review_submit(
    link_id: LinkId, body: ReviewDecision, session: Session, request: Request, response: Response
) -> ReviewOutcome:
    """Approve (after re-authentication, then execute) or reject the one action; the agent learns only the
    outcome."""
    response.headers.update(REVIEW_HEADERS)
    approvals = approvals_of(request)
    link, action = await anyio.to_thread.run_sync(_open, request, link_id)
    if body.decision == "reject":
        # P24 review r2: a credential in the note is refused before the single-use link is spent
        try:
            await anyio.to_thread.run_sync(approvals.check_reject_text, body.reason)
        except RejectTextError as exc:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from None
        await anyio.to_thread.run_sync(refuse_panel_password, request, body.reason)  # P24.13
        await anyio.to_thread.run_sync(_use, request, link_id)
        try:
            await anyio.to_thread.run_sync(
                lambda: approvals.reject(
                    action.action_id,
                    session_id=session.session_id,
                    reason=body.reason,
                    reason_code=body.reason_code,
                )
            )
        except ApprovalError as exc:
            await anyio.to_thread.run_sync(_record, request, link_id, "failed", str(exc))
            raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from None
        await anyio.to_thread.run_sync(_record, request, link_id, "rejected")
        return ReviewOutcome(action_id=action.action_id, outcome="rejected", status="rejected", detail=None)
    # P24.50: while ad account changes are off the link is not spent and the change keeps waiting
    try:
        await anyio.to_thread.run_sync(approvals.check_writes_on)
        # P24.98: a key this process cannot open is a 503 here, before the link is spent
        await anyio.to_thread.run_sync(approvals.check_signing_key)
    except ApprovalError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from None
    # ADR-0044: every approval from a link re-authenticates, before the link is used and before approve
    reauthenticate(request, body.password, body.totp_code, both_factors=True)
    await anyio.to_thread.run_sync(_use, request, link_id)
    try:
        approval_id = await anyio.to_thread.run_sync(
            lambda: approvals.approve(
                action.action_id,
                session_id=session.session_id,
                reauthenticated=True,
                review_digest=link.payload_digest,
            )
        )
    except ApprovalError as exc:
        if str(exc) == WRITES_OFF:
            # P24 review r1: switched off after the check above, nothing was approved: the link stays usable
            await anyio.to_thread.run_sync(_release, request, link_id)
        else:
            await anyio.to_thread.run_sync(_record, request, link_id, "failed", str(exc))
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from None
    done = await execute_outcome(approvals, action.action_id, approval_id)
    kept, kind = await anyio.to_thread.run_sync(latest_outcome, ProposalStore(state_engine(request)), action)
    read_back = None if kept is None else ReadBack(**kept)
    if done.status in APPLIED:
        await anyio.to_thread.run_sync(_record, request, link_id, "approved_and_applied")
        return ReviewOutcome(
            action_id=action.action_id,
            outcome="approved_and_applied",
            status=done.status,
            detail=done.detail,
            read_back=read_back,
            outcome_kind=kind,
        )
    reason = done.status if done.detail is None else f"{done.status}: {done.detail}"
    await anyio.to_thread.run_sync(_record, request, link_id, "failed", reason)
    return ReviewOutcome(
        action_id=action.action_id,
        outcome="failed",
        status=done.status,
        detail=done.detail,
        read_back=read_back,
        outcome_kind=kind,
    )
