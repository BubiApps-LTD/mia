# SPDX-License-Identifier: AGPL-3.0-only

"""Write proposals (P9.01, docs/writes/approval-engine.md): ``actions_propose`` and its read side.

A proposal records what an agent wants changed; it has no effect on an ad account. Approval happens only in
the panel (U-02) and execution only through ``ApprovalService`` (P9.03); this module imports neither.

``propose`` checks every action of a plan before anything is written (all or nothing):

1. the action type, platform and entity kind are in the v1 catalog (``mia.actions.catalog``) and a write
   spec exists for them (``mia.actions.spec``);
2. the connection is one of the project's active connections of that platform and the user completed
   "Enable writes" for it (D-13: its write credential is saved);
3. **binding (U-09):** a campaign is checked before any API call; for an ad set, ad group, ad or keyword
   the live read gives its campaign, which is checked before the result is used. A campaign belongs to the
   project when the project's state binding says so, or (without one) when the published
   ``link.campaign_app`` assigns it to the project. A refusal names neither the other project nor the
   entity's name;
4. no action on the entity has an unknown outcome (``dispatching`` / ``unknown``);
5. the write master switch is on and the action type is enabled for the platform (P9.02, before any API
   call);
6. the live state is read (``live_get``) and the spec plans the change: touched fields, before/after, the
   inverse action, platform warnings and the guardrail impact; a platform constraint breach refuses the plan;
7. **guardrails (S-05, P9.02):** the per-action limits, the entity's budget ceiling, the account's daily
   increase limit and the daily action limit, counting what pending, in-flight and recently applied actions
   reserve (``mia.actions.guardrails``); they run again inside the write transaction;
8. the evidence queries run in the project scope through the query sandbox and their first rows are kept as
   a snapshot.

The proposal is then written with every action in ``pending_approval``, a payload digest per action (the
approval is bound to it, P9.03) and one audit event each. Pending actions expire 24 hours after the proposal.

``get`` shows what the panel review shows per action (P17.25): the guardrail results, whether approving needs
re-authentication, whether "approve all" covers it, whether undo is available and, for a ``manual_required``
action, the direct link into the platform UI (``manual_link``). ``cancel`` takes a reason (kept in the audit
event) and closes a ``manual_required`` step as ``cancelled`` too (``mia.actions.manual``); it sends nothing.

``propose_undo`` (P17.26) records an applied action's stored inverse as a new proposal of the caller, which
waits for its own per-action approval like any other; a still-pending earlier undo by the same proposer is
replayed. ``verify_manual`` reads a ``manual_required`` step back through the live read and marks it
``applied`` only when every changed field holds (``mia.actions.manual``). The panel and MCP share both.
"""

import math
import secrets
import time
from collections import deque
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from functools import partial
from typing import Any, Final, Literal

import anyio.to_thread
from sqlalchemy import Connection as SAConnection
from sqlalchemy import Engine

from mia.actions import catalog, state_machine
from mia.actions.guardrails import (
    APPLIED,
    LIMIT_DEFAULTS,
    PERCENT_LIMITS,
    GuardrailSettings,
    GuardrailStore,
    GuardrailViolation,
    Planned,
    Verdict,
    evaluate,
    reservation,
)
from mia.actions.manual import (
    ENGINE_ACTOR,
    GUARDRAIL_PREFIX,
    GUARDRAIL_STATUS,
    MANUAL,
    NOT_CONFIRMED_FIELD,
    READ_BACK_CHECK,
    ManualLink,
    ManualSteps,
    Outcome,
    field_outcomes,
    reason_detail,
)
from mia.actions.platforms import WRITE_SPECS
from mia.actions.spec import ActionRejectedError, Impact, PartialInverse, WriteSpecs
from mia.actions.store import (
    ActionRecord,
    EntityChange,
    EventRecord,
    NewAction,
    NewProposal,
    ProposalRecord,
    ProposalStore,
    digest_of,
    dumps,
    iso,
    pending_counts,
    plain,
)
from mia.connectors.base.live import EntityNotFoundError, LiveEntity
from mia.state.connections import writes_enabled
from mia.state.live_reads import record_live_read
from mia.state.projects import ProjectSnapshot, ProjectStore

LIFETIME: Final = timedelta(hours=24)
MAX_ACTIONS: Final = 20
MAX_EVIDENCE: Final = 5
MAX_RATIONALE: Final = 4_000
MAX_KEY: Final = 200
MAX_PARAMS_BYTES: Final = 20_000
MAX_EVIDENCE_BYTES: Final = 12_000
LIVE_READ_LIMIT: Final = (30, timedelta(minutes=1))
"""``live_entity_get`` reads per token per sliding window (P9.19): each read is an ad platform API call."""
EVIDENCE_ACCESS: Final = "access"
"""The key of an evidence snapshot's access digest: the reading token's table access and the exposure
policy it was read under. Only a caller with the same digest gets the snapshot's result back (S-10)."""
PARTIAL: Final = frozenset({"partially_applied", "reconciled_partially_applied"})
LIST_DEFAULT: Final = 20
LIST_MAX: Final = 100
STATUS_FIELD: Final = "status"
NOT_IN_PROJECT: Final = "the entity is not assigned to this project or does not exist"
WRITES_NOT_ENABLED: Final = (
    'writes are not enabled for this connection; the user completes "Enable writes" for it on the '
    "panel's Connections page (a separate write credential, D-13)"
)

UNDO_KEYS: Final = 100
"""How many undo proposals one proposer may record for one applied action."""

LiveRead = Callable[[str, str, str], Awaitable[LiveEntity]]
"""(connection_id, source, entity) -> the entity's live state; ``EntityNotFoundError`` outside the account."""
Assignment = Callable[[str, str], str | None]
"""(source, campaign_id) -> the project the published ``link.campaign_app`` assigns it to, or ``None``."""
EvidenceRun = Callable[[str], Mapping[str, Any]]
"""SQL -> a result snapshot, run in the proposal's project scope with the proposer's permissions."""


def approve_all_eligible(action: ActionRecord) -> bool:
    """The panel's "approve all" covers it: pending, no re-authentication needed, every guardrail passed."""
    return (
        action.status == state_machine.PENDING
        and not action.reauth_required
        and all(c.get("result") == "pass" for c in action.guardrails)
    )


WHY_WRITES_OFF: Final = (
    'writes are off: the human turns on "Allow ad account changes" on MIA\'s Guardrails page '
    "/actions/guardrails"
)
WHY_TYPE_OFF: Final = (
    "not enabled for this platform: the human turns it on on MIA's Guardrails page /actions/guardrails"
)
"""``actions_capabilities``' ``why_not_enabled`` names the page where the human turns writes on (P24.79)."""


class ProposalError(ValueError):
    """A refused request; the message is safe to show the agent."""


class GuardrailOffError(ProposalError):
    """A proposal refused because the human has not turned writes or its action type on (P24.79).

    The message is the guardrail's own text (``writes:guard`` checks it); ``source`` and ``action_type`` let
    the MCP layer name the Guardrails page where the human turns them on."""

    def __init__(self, message: str, source: str, action_type: str) -> None:
        super().__init__(message)
        self.source = source
        self.action_type = action_type


class WritesOffError(GuardrailOffError):
    """The write master switch is off."""


class ActionTypeOffError(GuardrailOffError):
    """The master switch is on but this action type is not enabled for the platform."""


@dataclass(frozen=True)
class Proposer:
    token_id: str
    projects: tuple[str, ...] | None  # None = every project
    by: str | None = None
    """The audit actor when not the MCP token: the panel undo (P9.04) proposes as ``panel:<session>``."""

    def may_use(self, project_id: str) -> bool:
        return self.projects is None or project_id in self.projects

    @property
    def actor(self) -> str:
        return self.by if self.by is not None else f"token:{self.token_id}"


@dataclass(frozen=True)
class ActionInput:
    source: str
    entity: str
    action_type: str
    params: Mapping[str, Any] = field(default_factory=dict)
    connection_id: str | None = None


@dataclass(frozen=True)
class EvidenceInput:
    sql: str
    label: str | None = None


NO_REJECTION: Final[dict[str, str | None]] = {"reject_reason_code": None, "reject_reason": None}


def _rejections(trail: Sequence[EventRecord]) -> dict[str, dict[str, str | None]]:
    """Per rejected action: the human's reason code and text from its rejection event (P24.12). A rejection
    recorded before the codes existed reads ``None`` for the code; the default detail is no text."""
    out: dict[str, dict[str, str | None]] = {}
    for event in trail:
        if event.to_status == "rejected":
            text = event.detail if event.detail != catalog.REJECT_DEFAULT_DETAIL else None
            out[event.action_id] = {"reject_reason_code": event.reason_code, "reject_reason": text}
    return out


OutcomeKind = Literal["not_confirmed", "guardrail"]
"""``outcome_kind`` (P24.49): what the newest event says beyond the status."""
OUTCOME_NOT_CONFIRMED: Final = "not_confirmed"
"""``outcome_kind`` (P24.49): the newest read-back confirmed no field because a dependency moved."""
OUTCOME_GUARDRAIL: Final = "guardrail"
"""``outcome_kind`` (P24.49): a guardrail refused the action before anything was sent."""


def serialized_read_back(action: ActionRecord, kept: Mapping[str, Any] | None) -> dict[str, Any] | None:
    """A kept read-back as the views serve it (P24.49): its ``check`` (``read_back`` for events written
    before it existed) and, per field, the engine's ``outcome`` (:func:`field_outcomes`)."""
    if kept is None:
        return None
    outcomes = field_outcomes(action, kept)
    return {
        **kept,
        "check": kept.get("check", READ_BACK_CHECK),
        "fields": [{**f, "outcome": outcomes.get(str(f.get("field")))} for f in kept.get("fields") or []],
    }


def outcome_kind(action: ActionRecord, newest: EventRecord | None) -> OutcomeKind | None:
    """What the newest event says beyond the status (P24.49): ``guardrail`` for a guardrail refusal,
    ``not_confirmed`` for a read-back whose changed fields held only through a moved dependency, else
    ``None``. Engine verdicts only (U-01): the prefix counts only on an event the engine wrote as a refusal
    (status ``failed``, actor ``system``), never on a person's reject note that happens to start with it
    (P24.73)."""
    if newest is None:
        return None
    if (
        newest.to_status == GUARDRAIL_STATUS
        and newest.actor == ENGINE_ACTOR
        and (newest.detail or "").startswith(GUARDRAIL_PREFIX)
    ):
        return OUTCOME_GUARDRAIL
    if (
        newest.read_back is not None
        and NOT_CONFIRMED_FIELD in field_outcomes(action, newest.read_back).values()
    ):
        return OUTCOME_NOT_CONFIRMED
    return None


def outcome_kinds(
    actions: Sequence[ActionRecord], trail: Sequence[EventRecord]
) -> dict[str, OutcomeKind | None]:
    """:func:`outcome_kind` of every action from its newest event in ``trail`` (oldest first)."""
    newest: dict[str, EventRecord] = {}
    for event in trail:
        newest[event.action_id] = event
    return {a.action_id: outcome_kind(a, newest.get(a.action_id)) for a in actions}


def latest_outcome(
    store: ProposalStore, action: ActionRecord
) -> tuple[dict[str, Any] | None, OutcomeKind | None]:
    """(the newest event's read-back as served, the action's ``outcome_kind``) for the review page."""
    trail = store.events([action.action_id])
    newest = trail[-1] if trail else None
    kept = None if newest is None else serialized_read_back(action, newest.read_back)
    return kept, outcome_kind(action, newest)


def _new_id(prefix: str) -> str:
    return f"{prefix}_{secrets.token_hex(8)}"


def payload_digest(project_id: str, action: NewAction) -> str:
    """Hex SHA-256 of the canonical payload: what an approval is bound to (P9.03)."""
    return digest_of(
        project_id,
        action.connection_id,
        action.source,
        action.entity,
        action.action_type,
        action.params,
        action.before,
        action.after,
    )


def assigned(
    snapshot: ProjectSnapshot,
    assignment: Assignment,
    project: str,
    connection: str,
    source: str,
    campaign: str,
) -> bool:
    """U-09: the state binding of the campaign decides; without one the published link assignment."""
    bound = [
        b.project_id
        for b in snapshot.bindings
        if b.connection_id == connection and b.selector_type == "campaign" and b.selector_value == campaign
    ]
    if bound:
        return bound == [project]
    return assignment(source, campaign) == project


def _kind(entity: str) -> tuple[str, str]:
    kind, sep, entity_id = entity.strip().partition("/")
    if not sep or not kind or not entity_id or "/" in entity_id:
        raise ProposalError("entity must be <kind>/<id>, e.g. campaign/123 or adset/456")
    return kind, entity_id


class ProposalService:
    """Proposals over ``state.sqlite``; ``live_read`` and ``assignment`` come from the app (or a test)."""

    def __init__(
        self,
        state: Callable[[], Engine | None],
        live_read: LiveRead,
        assignment: Assignment,
        *,
        specs: WriteSpecs = WRITE_SPECS,
        clock: Callable[[], datetime] | None = None,
        lifetime: timedelta = LIFETIME,
        panel_base: Callable[[], str | None] | None = None,
        ui_link: ManualLink | None = None,
        live_read_limit: tuple[int, timedelta] = LIVE_READ_LIMIT,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self._state = state
        self._live_read_limit = live_read_limit
        self._monotonic = monotonic
        self._live_reads_by_token: dict[str, deque[float]] = {}
        self._ui_link = ui_link
        self._live_read = live_read
        self._assignment = assignment
        self._specs = specs
        self._clock = clock or (lambda: datetime.now(UTC))
        self._lifetime = lifetime
        self._panel_base = panel_base or (lambda: None)

    # --- plumbing ---------------------------------------------------------------------------------------

    def _engine(self) -> Engine:
        engine = self._state()
        if engine is None:
            raise ProposalError("MIA is starting; try again in a moment")
        return engine

    def _store(self) -> ProposalStore:
        return ProposalStore(self._engine())

    def guardrails(self) -> GuardrailStore:
        return GuardrailStore(self._engine(), self._clock)

    def _steps(self) -> ManualSteps:
        return ManualSteps(self._engine, self._clock, self._ui_link, ProposalError)

    async def manual_link(self, action_id: str) -> str | None:
        """A ``manual_required`` action's page in the platform UI, as the panel review shows it (P17.25)."""
        return await self._steps().link(action_id)

    def _project(self, proposer: Proposer, project: str) -> ProjectSnapshot:
        if not isinstance(project, str) or not project.strip():
            raise ProposalError("project is required: a project ID (see project_resolve)")
        if not proposer.may_use(project):
            raise ProposalError("this token may not use that project")
        snapshot = ProjectStore(self._engine()).snapshot()
        if snapshot.project(project) is None:
            raise ProposalError("unknown project; use project_resolve or projects_list")
        return snapshot

    def supports(self, source: str, action_type: str) -> bool:
        """A write spec for ``action_type`` on ``source`` exists in this version."""
        return (source, action_type) in self._specs

    def expire_due(self) -> list[str]:
        """Expire the pending actions whose proposal is older than the lifetime (run before every call)."""
        return self._store().expire_due(self._clock())

    def panel_url(self, proposal_id: str) -> str:
        base = self._panel_base()
        path = f"/actions/{proposal_id}"
        return f"{base.rstrip('/')}{path}" if base else path

    # --- propose ----------------------------------------------------------------------------------------

    async def propose(
        self,
        proposer: Proposer,
        project: str,
        actions: Sequence[ActionInput],
        rationale: str,
        *,
        evidence: Sequence[EvidenceInput] = (),
        evidence_run: EvidenceRun | None = None,
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        snapshot = await anyio.to_thread.run_sync(self._project, proposer, project)
        self._check_request(actions, rationale, evidence, idempotency_key)
        await anyio.to_thread.run_sync(self.expire_due)
        if idempotency_key is not None:
            store = self._store()
            found = await anyio.to_thread.run_sync(
                store.by_idempotency_key, proposer.token_id, project, idempotency_key
            )
            if found is not None:
                return {**await anyio.to_thread.run_sync(self._view, found), "replayed": True}
        rules = await anyio.to_thread.run_sync(self.guardrails().settings)
        planned: list[tuple[NewAction, Impact]] = []
        errors: list[str] = []
        off: GuardrailOffError | None = None
        for n, action in enumerate(actions, start=1):
            try:
                planned.append(await self._plan(snapshot, project, action, rules))
            except ProposalError as exc:
                errors.append(f"action {n}: {exc}")
                if off is None and isinstance(exc, GuardrailOffError):
                    off = exc
        if errors:
            message = "proposal refused, nothing recorded: " + "; ".join(errors)
            if off is not None:  # P24.79: the MCP layer names the Guardrails page for the first one
                raise type(off)(message, off.source, off.action_type)
            raise ProposalError(message)
        await anyio.to_thread.run_sync(self._guarded, planned, None)
        snapshots = await anyio.to_thread.run_sync(self._evidence, evidence, evidence_run)
        now = self._clock()
        proposal = NewProposal(
            proposal_id=_new_id("prop"),
            project_id=project,
            token_id=proposer.token_id,
            idempotency_key=idempotency_key,
            rationale=rationale.strip(),
            evidence=snapshots,
            created_at=now,
            expires_at=now + self._lifetime,
            actions=[a for a, _ in planned],
        )
        await anyio.to_thread.run_sync(self._create, proposal, planned, proposer.actor)
        return {**await anyio.to_thread.run_sync(self._view, proposal.proposal_id), "replayed": False}

    def _guarded(
        self, planned: Sequence[tuple[NewAction, Impact]], conn: SAConnection | None
    ) -> list[NewAction]:
        """The plan's actions with their guardrail verdicts; ``ProposalError`` naming each broken one."""
        if conn is None:
            with self._engine().connect() as own:
                return self._guarded(planned, own)
        rules = self.guardrails().settings(conn)
        verdicts = evaluate(
            rules,
            [
                Planned(a.connection_id, a.source, a.action_type, a.entity, a.entity_kind, impact)
                for a, impact in planned
            ],
            reservation(conn, self._clock()),
        )
        errors = [
            f"action {n}: guardrail: {v}"
            for n, v in enumerate(verdicts, start=1)
            if isinstance(v, GuardrailViolation)
        ]
        if errors:
            raise ProposalError("proposal refused, nothing recorded: " + "; ".join(errors))
        out: list[NewAction] = []
        for (a, _), v in zip(planned, verdicts, strict=True):
            assert isinstance(v, Verdict)  # noqa: S101 - errors were raised above
            out.append(
                NewAction(
                    **{
                        **a.__dict__,
                        "guardrails": [dict(c) for c in v.checks],
                        "budget_increase": v.budget_increase,
                        "budget_currency": v.currency,
                        "reauth_required": v.reauth_required,
                    }
                )
            )
        return out

    def _create(self, proposal: NewProposal, planned: Sequence[tuple[NewAction, Impact]], actor: str) -> None:
        store = self._store()

        def precheck(conn: SAConnection) -> list[NewAction]:
            # again inside the write transaction: a dispatch may have started, a setting or another
            # proposal's reservation may have changed meanwhile
            for a in proposal.actions:
                if store.blocking(a.source, a.connection_id, a.entity, conn):
                    raise ProposalError(
                        "proposal refused, nothing recorded: an action on one of its entities has an "
                        "unknown outcome; wait until it is reconciled"
                    )
            return self._guarded(planned, conn)

        store.create(proposal, actor, precheck)

    @staticmethod
    def _check_request(
        actions: Sequence[ActionInput],
        rationale: str,
        evidence: Sequence[EvidenceInput],
        idempotency_key: str | None,
    ) -> None:
        if not 1 <= len(actions) <= MAX_ACTIONS:
            raise ProposalError(f"a proposal holds 1 to {MAX_ACTIONS} actions")
        if not isinstance(rationale, str) or not rationale.strip():
            raise ProposalError("rationale is required: why the change, in plain text")
        if len(rationale) > MAX_RATIONALE:
            raise ProposalError(f"rationale is limited to {MAX_RATIONALE} characters")
        if len(evidence) > MAX_EVIDENCE:
            raise ProposalError(f"at most {MAX_EVIDENCE} evidence queries")
        if idempotency_key is not None and not 1 <= len(idempotency_key) <= MAX_KEY:
            raise ProposalError(f"idempotency_key is 1 to {MAX_KEY} characters")
        for n, action in enumerate(actions, start=1):
            if len(dumps(action.params).encode()) > MAX_PARAMS_BYTES:
                raise ProposalError(f"action {n}: params are limited to {MAX_PARAMS_BYTES} bytes")

    def _connection(
        self, snapshot: ProjectSnapshot, project: str, action: ActionInput, *, writes: bool = True
    ) -> str:
        bound = {b.connection_id for b in snapshot.bindings if b.project_id == project}
        candidates = sorted(
            c.connection_id
            for c in snapshot.connections
            if c.source == action.source and (c.connection_id in bound or c.owner_project_id == project)
        )
        if action.connection_id is not None:
            if action.connection_id not in candidates:
                raise ProposalError("connection_id is not a connection of this platform bound to the project")
            chosen = action.connection_id
        elif len(candidates) == 1:
            chosen = candidates[0]
        elif not candidates:
            raise ProposalError(f"the project has no {action.source} connection")
        else:
            raise ProposalError(f"the project has several {action.source} connections; give connection_id")
        status = next(c.status for c in snapshot.connections if c.connection_id == chosen)
        if status != "active":
            raise ProposalError(f"the connection is {status}; renew it on the Connections page first")
        if writes and not writes_enabled(self._engine(), chosen):
            raise ProposalError(WRITES_NOT_ENABLED)
        return chosen

    def _assigned(
        self, snapshot: ProjectSnapshot, project: str, connection: str, source: str, campaign: str
    ) -> bool:
        return assigned(snapshot, self._assignment, project, connection, source, campaign)

    async def _plan(
        self, snapshot: ProjectSnapshot, project: str, action: ActionInput, rules: GuardrailSettings
    ) -> tuple[NewAction, Impact]:
        source, action_type = action.source, action.action_type
        if source not in catalog.PLATFORMS:
            raise ProposalError(f"platform must be one of {', '.join(catalog.PLATFORMS)}")
        if action_type not in catalog.ACTION_TYPES:
            raise ProposalError(
                f"{action_type!r} is not a v1 action ({', '.join(catalog.ACTION_TYPES)}); campaign creation, "
                "creatives, strategy type changes and audiences are never proposed"
            )
        kind, entity_id = _kind(action.entity)
        kinds = catalog.entity_kinds(action_type, source)
        if kind not in kinds:
            allowed = ", ".join(kinds) if kinds else "none"
            raise ProposalError(f"{action_type} on {source} applies to: {allowed}")
        if not isinstance(action.params, Mapping):
            raise ProposalError("params must be an object")
        spec = self._specs.get((source, action_type))
        if spec is None:
            raise ProposalError(f"{action_type} on {source} is not supported by this version yet")
        extra = sorted(str(k) for k in set(action.params) - spec.params)
        if extra:  # P24.87: a pending record holds only the keys its action type defines (U-02 hygiene)
            raise ProposalError(
                f"params of {action_type} on {source} take only: {', '.join(sorted(spec.params))}; "
                f"not taken: {', '.join(extra)}"
            )
        try:
            rules.check_enabled(source, action_type)
        except GuardrailViolation as exc:
            off = WritesOffError if not rules.master_switch else ActionTypeOffError
            raise off(str(exc), source, action_type) from None
        connection = self._connection(snapshot, project, action)
        entity = f"{kind}/{entity_id}"
        if kind == "campaign" and not await anyio.to_thread.run_sync(
            self._assigned, snapshot, project, connection, source, entity_id
        ):
            raise ProposalError(NOT_IN_PROJECT)
        store = self._store()
        if await anyio.to_thread.run_sync(store.blocking, source, connection, entity):
            raise ProposalError(
                "an action on this entity has an unknown outcome; wait until it is reconciled"
            )
        try:
            live = await self._live_read(connection, source, entity)
        except EntityNotFoundError:
            raise ProposalError(NOT_IN_PROJECT) from None
        campaign = entity_id if kind == "campaign" else str(live.fields.get("campaign_id") or "")
        if not campaign or not await anyio.to_thread.run_sync(
            self._assigned, snapshot, project, connection, source, campaign
        ):
            raise ProposalError(NOT_IN_PROJECT)
        try:
            change = spec.plan(kind, action.params, live)
        except ActionRejectedError as exc:
            raise ProposalError(str(exc)) from None
        touched = tuple(dict.fromkeys((*change.touched, STATUS_FIELD)))
        unknown = sorted(set(change.after) - set(touched))
        if unknown:  # pragma: no cover - a spec bug, not agent input
            raise ProposalError(f"the plan changes untouched fields: {', '.join(unknown)}")
        new = NewAction(
            action_id=_new_id("act"),
            connection_id=connection,
            source=source,
            entity=entity,
            entity_kind=kind,
            campaign_id=campaign,
            action_type=action_type,
            params=plain(action.params),
            before=plain({f: live.fields.get(f) for f in touched}),
            after=plain(dict(change.after)),
            inverse=plain({"action_type": change.inverse_action, "params": dict(change.inverse_params)}),
            warnings=list(change.warnings),
            live_read_at=live.read_at,
            payload_digest="",
        )
        return NewAction(**{**new.__dict__, "payload_digest": payload_digest(project, new)}), change.impact

    # --- live read (P9.18) -------------------------------------------------------------------------------

    async def live_entity(
        self, proposer: Proposer, project: str, source: str, entity: str, connection_id: str | None = None
    ) -> dict[str, Any]:
        """The current state of one campaign, ad set / ad group, ad or keyword of the project, read from the
        platform's API through the project's connection (its read credential; writes need not be enabled),
        and kept in ``live_entity_reads`` for ``hist.live_entity_reads``.

        The binding check is the proposal's (U-09): a campaign is checked before the API call, any other
        entity after the read gives its campaign; a refusal names nothing of another project and keeps
        nothing. Reading changes nothing on the account."""
        snapshot = await anyio.to_thread.run_sync(self._project, proposer, project)
        if source not in catalog.PLATFORMS:
            raise ProposalError(f"platform must be one of {', '.join(catalog.PLATFORMS)}")
        kind, entity_id = _kind(entity)
        kinds = catalog.live_kinds(source)
        if kind not in kinds:
            raise ProposalError(f"live_entity_get on {source} reads: {', '.join(kinds)}")
        connection = await anyio.to_thread.run_sync(
            partial(
                self._connection,
                snapshot,
                project,
                ActionInput(source, entity, "", {}, connection_id),
                writes=False,
            )
        )
        entity = f"{kind}/{entity_id}"
        if kind == "campaign" and not await anyio.to_thread.run_sync(
            self._assigned, snapshot, project, connection, source, entity_id
        ):
            raise ProposalError(NOT_IN_PROJECT)
        self._take_live_read_slot(proposer.token_id)
        try:
            live = await self._live_read(connection, source, entity)
        except EntityNotFoundError:
            raise ProposalError(NOT_IN_PROJECT) from None
        except Exception as exc:
            raise ProposalError(f"the live read failed ({type(exc).__name__}); try again") from None
        campaign = entity_id if kind == "campaign" else str(live.fields.get("campaign_id") or "")
        if not campaign or not await anyio.to_thread.run_sync(
            self._assigned, snapshot, project, connection, source, campaign
        ):
            raise ProposalError(NOT_IN_PROJECT)
        fields = plain(dict(live.fields))
        read_id = await anyio.to_thread.run_sync(
            partial(
                record_live_read,
                self._engine(),
                project_id=project,
                connection_id=connection,
                source=source,
                entity_kind=kind,
                entity_id=entity_id,
                campaign_id=campaign,
                fields=fields,
                read_at=live.read_at,
            )
        )
        return {
            "read_id": read_id,
            "project_id": project,
            "source": source,
            "connection_id": connection,
            "entity": entity,
            "entity_kind": kind,
            "campaign_id": campaign,
            "read_at": iso(live.read_at),
            "fields": fields,
        }

    def _take_live_read_slot(self, token_id: str) -> None:
        """Count one live read of ``token_id`` in the sliding window, or refuse it before the platform call
        (P9.19). In memory: one MIA process serves MCP (U-06); a restart starts the window anew. The window
        runs on the monotonic clock (P9.21): a wall-clock correction neither blocks a token nor frees it."""
        limit, span = self._live_read_limit
        window = span.total_seconds()
        now = self._monotonic()
        recent = self._live_reads_by_token.setdefault(token_id, deque())
        while recent and recent[0] <= now - window:
            recent.popleft()
        if len(recent) >= limit:
            wait = max(1, math.ceil(recent[0] + window - now))
            raise ProposalError(
                f"live_entity_get allows {limit} reads per {int(window)} seconds per token; "
                f"try again in {wait} seconds"
            )
        recent.append(now)

    @staticmethod
    def _evidence(evidence: Sequence[EvidenceInput], run: EvidenceRun | None) -> list[dict[str, Any]]:
        if evidence and run is None:
            raise ProposalError("evidence queries need the read scope")
        out: list[dict[str, Any]] = []
        for n, item in enumerate(evidence, start=1):
            if not isinstance(item.sql, str) or not item.sql.strip():
                raise ProposalError(f"evidence {n}: sql is required")
            try:
                snapshot = dict(run(item.sql)) if run is not None else {}
            except ProposalError as exc:
                raise ProposalError(f"evidence {n}: {exc}") from None
            out.append({"label": item.label, "sql": item.sql, **snapshot})
        if len(dumps(out).encode()) > MAX_EVIDENCE_BYTES:
            raise ProposalError(
                f"the evidence snapshots exceed {MAX_EVIDENCE_BYTES} bytes; aggregate or narrow the queries"
            )
        return out

    # --- undo -------------------------------------------------------------------------------------------

    async def undo_input(self, action: ActionRecord) -> ActionInput:
        """The undo of an applied action as a new action input: its stored inverse. For a partially applied
        bulk action (a spec with ``applied_inverse``) the inverse is narrowed to the items whose changed
        field holds its expected value in a fresh live read, so the undo never names an item that was not
        applied; ``ProposalError`` when none is left."""
        inverse = action.inverse
        params = dict(inverse.get("params") or {})
        spec: object = self._specs.get((action.source, action.action_type))
        if action.status in PARTIAL and isinstance(spec, PartialInverse):
            try:
                live = await self._live_read(action.connection_id, action.source, action.entity)
            except EntityNotFoundError:
                raise ProposalError("the entity is no longer in the account; nothing to undo") from None
            except Exception as exc:
                raise ProposalError(f"the live read failed ({type(exc).__name__}); try again") from None
            now = plain({f: live.fields.get(f) for f in action.after})
            applied = [f for f in action.after if now[f] == action.after[f]]
            params = spec.applied_inverse(params, applied)
            if not applied or not any(isinstance(v, list) and v for v in params.values()):
                raise ProposalError("nothing the action changed holds any more; nothing to undo")
        return ActionInput(
            source=action.source,
            entity=action.entity,
            action_type=str(inverse.get("action_type")),
            params=params,
            connection_id=action.connection_id,
        )

    def action(self, proposer: Proposer, project: str, action_id: str) -> ActionRecord:
        """The action ``action_id`` of ``project`` as the proposer may see it; refused for any other project
        (U-09)."""
        self._project(proposer, project)
        action = self._store().action(action_id) if isinstance(action_id, str) else None
        if action is None or action.project_id != project:
            raise ProposalError("unknown action in this project; see actions_get")
        return action

    def _undo_key(self, proposer: Proposer, action: ActionRecord) -> str:
        """The idempotency key of an undo: the proposer's still-pending earlier undo is replayed, else a
        fresh key."""
        self.expire_due()
        store = self._store()
        for n in range(1, UNDO_KEYS + 1):
            key = f"undo:{action.action_id}:{n}"
            found = store.by_idempotency_key(proposer.token_id, action.project_id, key)
            if found is None:
                return key
            record = store.get(found)
            if record is not None and any(a.status == state_machine.PENDING for a in record.actions):
                return key
        raise ProposalError("this action was undone too many times")

    async def propose_undo(
        self, proposer: Proposer, project: str, action_id: str, *, requested: str
    ) -> dict[str, Any]:
        """Propose the stored inverse of an applied action as a new proposal (P9.04, P17.26): it needs its
        own per-action approval in the panel like any proposal (U-02); ``requested`` names who asked."""
        action = await anyio.to_thread.run_sync(self.action, proposer, project, action_id)
        if action.status not in APPLIED or not action.inverse:
            raise ProposalError(f"the action is {action.status}; only an applied one can be undone")
        key = await anyio.to_thread.run_sync(self._undo_key, proposer, action)
        rationale = (
            f"Undo of action {action.action_id} ({action.action_type} on {action.entity}), requested "
            f"{requested}: back to the values read before it. {catalog.UNDO_NOTICE}"
        )
        undo = await self.undo_input(action)
        return await self.propose(proposer, action.project_id, [undo], rationale, idempotency_key=key)

    # --- manual steps -----------------------------------------------------------------------------------

    async def verify_manual(self, proposer: Proposer, project: str, action_id: str) -> Outcome:
        """Read back a manual step the user applied in the platform UI; ``applied`` only when every changed
        field holds, else it stays ``manual_required`` with the read-back audited. Nothing is sent."""
        await anyio.to_thread.run_sync(self.action, proposer, project, action_id)
        return await self._steps().verify(action_id, actor=proposer.actor, read=self._live_read)

    # --- cancel -----------------------------------------------------------------------------------------

    def cancel(
        self,
        proposer: Proposer,
        project: str,
        proposal_id: str,
        action_ids: Sequence[str] | None = None,
        reason: str | None = None,
    ) -> dict[str, Any]:
        """Cancel the pending actions and close the manual steps of a proposal (all, or ``action_ids``);
        repeatable. ``reason`` is kept as the audit detail; nothing is sent to the platform (P17.25)."""
        self._project(proposer, project)
        if reason is not None and not isinstance(reason, str):
            raise ProposalError("reason must be text")
        self.expire_due()
        record = self._visible(proposer, project, proposal_id)
        known = {a.action_id for a in record.actions}
        wanted = set(action_ids) if action_ids else known
        if wanted - known:
            raise ProposalError("action_ids must be actions of this proposal")
        store = self._store()
        now = self._clock()
        steps = self._steps()
        cancelled: list[str] = []
        for a in record.actions:
            if a.action_id not in wanted:
                continue
            if a.status == state_machine.PENDING:
                try:
                    store.transition(
                        a.action_id,
                        "cancelled",
                        actor=proposer.actor,
                        now=now,
                        detail=reason_detail(reason, "cancelled by the agent"),
                    )
                except state_machine.TransitionError:  # pragma: no cover - moved meanwhile (e.g. approved)
                    continue
                cancelled.append(a.action_id)
            elif a.status == MANUAL:
                detail = reason_detail(reason, "not applied; closed by the agent")
                if steps.close(a.action_id, "cancelled", proposer.actor, detail).status == "cancelled":
                    cancelled.append(a.action_id)
        return {**self._view(proposal_id), "cancelled": cancelled}

    # --- read -------------------------------------------------------------------------------------------

    def _visible(self, proposer: Proposer, project: str, proposal_id: str) -> ProposalRecord:
        record = self._store().get(proposal_id) if isinstance(proposal_id, str) else None
        if record is None or record.project_id != project or not proposer.may_use(record.project_id):
            raise ProposalError("unknown proposal in this project; see actions_list")
        return record

    def get(self, proposer: Proposer, project: str, proposal_id: str) -> dict[str, Any]:
        self._project(proposer, project)
        self.expire_due()
        self._visible(proposer, project, proposal_id)
        return self._view(proposal_id, events=True)

    def review(self, proposal_id: str) -> dict[str, Any] | None:
        """The panel's view of any proposal (every project, with its events); ``None`` if unknown."""
        self.expire_due()
        if not isinstance(proposal_id, str) or self._store().get(proposal_id) is None:
            return None
        return self._view(proposal_id, events=True)

    def list_proposals(
        self,
        proposer: Proposer,
        project: str | None,
        statuses: Sequence[str] | None = None,
        limit: int = LIST_DEFAULT,
        before: str | None = None,
    ) -> dict[str, Any]:
        """Proposals of one project, or of every project the proposer may use (``project=None``).

        One page of ``limit``: ``next_before`` is the cursor of the next page (pass it as ``before``), or
        ``None`` on the last page (P24.21).
        """
        if project is not None:
            self._project(proposer, project)
        if statuses is not None:
            bad = sorted(set(statuses) - set(state_machine.TRANSITIONS) - state_machine.FINAL)
            if bad:
                raise ProposalError(f"unknown status: {', '.join(bad)}")
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= LIST_MAX:
            raise ProposalError(f"limit must be between 1 and {LIST_MAX}")
        self.expire_due()
        projects = [project] if project is not None else proposer.projects
        if before is not None and (not isinstance(before, str) or len(before) > MAX_KEY):
            raise ProposalError("before must be a proposal ID from next_before")
        records = self._store().recent(projects, statuses, limit + 1, before)
        if records is None:
            raise ProposalError("unknown proposal in before")
        page = records[:limit]
        kinds = outcome_kinds(
            [a for r in page for a in r.actions],
            self._store().events([a.action_id for r in page for a in r.actions]),
        )
        return {
            "proposals": [self._summary(r, kinds) for r in page],
            "pending_approval": sum(pending_counts(self._engine(), projects, self._clock()).values()),
            "next_before": page[-1].proposal_id if len(records) > limit else None,
        }

    def _changed_since(self, record: ProposalRecord) -> dict[str, EntityChange]:
        """Per action ID: for an action still pending approval, whether MIA applied another action on the
        same connection and entity after its live read (P24.88). Only an action of the proposal's own
        project is named; one of another project is a bare flag (U-09). Read from MIA's store only; the
        full review's live re-check stays the guard against any change."""
        store = self._store()
        out = {a.action_id: EntityChange() for a in record.actions}
        pending = [a for a in record.actions if a.status == state_machine.PENDING]
        if not pending:
            return out
        with self._engine().connect() as conn:
            for a in pending:
                out[a.action_id] = store.changed_since(
                    a.connection_id, a.entity, a.live_read_at, a.action_id, record.project_id, conn
                )
        return out

    def _summary(
        self,
        record: ProposalRecord,
        kinds: Mapping[str, str | None],
        changed: Mapping[str, EntityChange] | None = None,
    ) -> dict[str, Any]:
        counts: dict[str, int] = {}
        for a in record.actions:
            counts[a.status] = counts.get(a.status, 0) + 1
        if changed is None:
            changed = self._changed_since(record)
        return {
            "proposal_id": record.proposal_id,
            "project_id": record.project_id,
            "created_at": record.created_at,
            "expires_at": record.expires_at,
            "statuses": dict(sorted(counts.items())),
            "actions": [
                {
                    "action_id": a.action_id,
                    "source": a.source,
                    "connection_id": a.connection_id,
                    "entity": a.entity,
                    "campaign_id": a.campaign_id,
                    "action_type": a.action_type,
                    "status": a.status,
                    "outcome_kind": kinds.get(a.action_id),
                    **changed[a.action_id].as_dict(),
                }
                for a in record.actions
            ],
            "panel_url": self.panel_url(record.proposal_id),
        }

    def _view(self, proposal_id: str, *, events: bool = False) -> dict[str, Any]:
        store = self._store()
        record = store.get(proposal_id)
        if record is None:  # pragma: no cover - callers pass an existing ID
            raise ProposalError("unknown proposal")
        trail = store.events([a.action_id for a in record.actions])
        rejections = _rejections(trail)
        kinds = outcome_kinds(record.actions, trail)
        by_id = {a.action_id: a for a in record.actions}
        changed = self._changed_since(record)
        view: dict[str, Any] = {
            **self._summary(record, kinds, changed),
            "rationale": record.rationale,
            "evidence": record.evidence,
            "actions": [
                {
                    "action_id": a.action_id,
                    "seq": a.seq,
                    "source": a.source,
                    "connection_id": a.connection_id,
                    "entity": a.entity,
                    "entity_kind": a.entity_kind,
                    "campaign_id": a.campaign_id,
                    "action_type": a.action_type,
                    "params": a.params,
                    "status": a.status,
                    "updated_at": a.updated_at,
                    "diff": [
                        {"field": f, "before": a.before.get(f), "after": a.after[f]}
                        for f in a.after
                        if a.after[f] != a.before.get(f)
                    ],
                    "before": a.before,
                    "inverse": a.inverse,
                    "warnings": a.warnings,
                    "live_read_at": a.live_read_at,
                    "payload_digest": a.payload_digest,
                    "guardrails": a.guardrails,
                    "reauthentication_required": a.reauth_required,
                    "approve_all_eligible": approve_all_eligible(a),
                    "undo_available": a.status in APPLIED and bool(a.inverse),
                    "outcome_kind": kinds.get(a.action_id),
                    **changed[a.action_id].as_dict(),
                    **rejections.get(a.action_id, NO_REJECTION),
                }
                for a in record.actions
            ],
            "notice": catalog.UNDO_NOTICE,
        }
        if events:
            view["events"] = [
                {
                    "action_id": e.action_id,
                    "at": e.at,
                    "from_status": e.from_status,
                    "to_status": e.to_status,
                    "actor": e.actor,
                    "detail": e.detail,
                    "reason_code": e.reason_code,
                    "read_back": serialized_read_back(by_id[e.action_id], e.read_back),
                }
                for e in trail
            ]
        return view

    def capabilities(self, proposer: Proposer, project: str) -> dict[str, Any]:
        """Platform x action type for the project: catalog, support, connection, constraints, guardrails."""
        snapshot = self._project(proposer, project)
        rules = self.guardrails().settings()
        bound = {b.connection_id for b in snapshot.bindings if b.project_id == project}
        platforms = []
        for source in catalog.PLATFORMS:
            connections = sorted(
                c.connection_id
                for c in snapshot.connections
                if c.source == source and (c.connection_id in bound or c.owner_project_id == project)
            )
            actions = []
            for action_type in catalog.ACTION_TYPES:
                kinds = catalog.entity_kinds(action_type, source)
                if not kinds:
                    continue
                supported = (source, action_type) in self._specs
                enabled = supported and rules.is_enabled(source, action_type)
                if enabled:
                    why = None
                elif not supported:
                    why = "not supported by this version yet"
                elif not rules.master_switch:
                    why = WHY_WRITES_OFF
                else:
                    why = WHY_TYPE_OFF
                actions.append(
                    {
                        "action_type": action_type,
                        "entity_kinds": list(kinds),
                        "description": catalog.ACTION_DESCRIPTIONS[action_type],
                        "supported": supported,
                        "enabled": enabled,
                        "why_not_enabled": why,
                    }
                )
            engine = self._engine()
            platforms.append(
                {
                    "platform": source,
                    "connections": connections,
                    "writes_enabled_connections": [c for c in connections if writes_enabled(engine, c)],
                    "account_limits": [
                        {
                            "connection_id": c,
                            "daily_budget_increase_limit": (
                                rules.account_limits[c].show() if c in rules.account_limits else None
                            ),
                        }
                        for c in connections
                    ],
                    "constraints": list(catalog.PLATFORM_CONSTRAINTS[source]),
                    "actions": actions,
                }
            )
        return {
            "project_id": project,
            "master_switch": "on" if rules.master_switch else "off",
            "proposal_lifetime_hours": int(self._lifetime.total_seconds() // 3600),
            "platforms": platforms,
            "guardrails": [
                {"rule": r, "default": d, "current": _current(rules, r, d)}
                for r, d in catalog.GUARDRAIL_DEFAULTS
            ],
            "notice": catalog.UNDO_NOTICE,
            "generated_at": iso(self._clock()),
        }


def _current(rules: GuardrailSettings, rule: str, default: str) -> str:
    """The installation's value of a guardrail rule, in the words of ``catalog.GUARDRAIL_DEFAULTS``."""
    if rule == "write_master_switch":
        return "on" if rules.master_switch else "off"
    if rule == "enablement":
        return f"{len(rules.enabled)} platform and action type pairs enabled"
    if rule in LIMIT_DEFAULTS:
        value = rules.limits[rule]
        if rule == "actions_applied_per_day":
            return str(value)
        return f"at most {value}%" if rule in PERCENT_LIMITS else f"at most {value}"
    if rule == "daily_budget_ceiling_per_entity":
        return "set per entity in the panel; no budget increase without it"
    if rule == "daily_budget_increase_per_account":
        return "set per account in the panel (see account_limits); no budget increase without it"
    return default
