# SPDX-License-Identifier: AGPL-3.0-only

"""Proposals, their actions and the action audit log in ``state.sqlite`` (revision 0014, P9.01).

A proposal's payload is written once (the triggers of revision 0014 refuse changing it or deleting any
row); afterwards only an action's ``status`` moves, through :meth:`ProposalStore.transition`, which checks
the move against the state machine, applies it only if the status is still the one it read (a concurrent
move loses) and appends the matching ``action_events`` row in the same transaction.
"""

import hashlib
import json
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any, Final

from sqlalchemy import Connection as SAConnection
from sqlalchemy import Engine, and_, func, insert, or_, select, update

from mia.actions import state_machine
from mia.state.schema import action_events, action_proposals, proposal_actions

MANUAL_LIFETIME: Final = timedelta(hours=24)
"""A ``manual_required`` step expires this long after it opened (P9.10); it stops reserving the limits."""
MANUAL: Final = "manual_required"
APPLIED_STATUSES: Final = frozenset(
    {"applied", "partially_applied", "reconciled_applied", "reconciled_partially_applied"}
)
"""Statuses of an action whose change (or part of it) holds on the platform."""


def iso(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _plain(value: object) -> object:
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, datetime | date):
        return value.isoformat()
    if isinstance(value, set | frozenset | tuple):
        return list(value)
    raise TypeError(f"{type(value).__name__} is not JSON serializable")


def dumps(value: object) -> str:
    """Canonical JSON (sorted keys, no spaces); decimals and times as strings."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"), default=_plain, ensure_ascii=False)


def plain(value: object) -> Any:
    """``value`` as JSON-ready data (decimals and times as strings)."""
    return json.loads(dumps(value))


def digest_of(
    project_id: str,
    connection_id: str,
    source: str,
    entity: str,
    action_type: str,
    params: Mapping[str, Any],
    before: Mapping[str, Any],
    after: Mapping[str, Any],
) -> str:
    """Hex SHA-256 of an action's canonical payload: what its approval is bound to (P9.03)."""
    payload = {
        "project_id": project_id,
        "connection_id": connection_id,
        "source": source,
        "entity": entity,
        "action_type": action_type,
        "params": params,
        "before": before,
        "after": after,
    }
    return hashlib.sha256(dumps(payload).encode()).hexdigest()


@dataclass(frozen=True)
class NewAction:
    action_id: str
    connection_id: str
    source: str
    entity: str
    entity_kind: str
    campaign_id: str
    action_type: str
    params: Mapping[str, Any]
    before: Mapping[str, Any]
    after: Mapping[str, Any]
    inverse: Mapping[str, Any]
    warnings: Sequence[str]
    live_read_at: datetime
    payload_digest: str
    guardrails: Sequence[Mapping[str, str]] = field(default_factory=tuple)
    """The guardrail checks the action passed at proposal time (P9.02)."""
    budget_increase: Decimal | None = None
    """The daily budget increase it reserves against its account's limit, in ``budget_currency``."""
    budget_currency: str | None = None
    reauth_required: bool = False


@dataclass(frozen=True)
class NewProposal:
    proposal_id: str
    project_id: str
    token_id: str
    idempotency_key: str | None
    rationale: str
    evidence: Sequence[Mapping[str, Any]]
    created_at: datetime
    expires_at: datetime
    actions: Sequence[NewAction]


@dataclass(frozen=True)
class ActionRecord:
    action_id: str
    proposal_id: str
    seq: int
    project_id: str
    connection_id: str
    source: str
    entity: str
    entity_kind: str
    campaign_id: str
    action_type: str
    params: dict[str, Any]
    before: dict[str, Any]
    after: dict[str, Any]
    inverse: dict[str, Any]
    warnings: list[str]
    live_read_at: str
    payload_digest: str
    status: str
    updated_at: str
    guardrails: list[dict[str, str]]
    budget_increase: str | None
    budget_currency: str | None
    reauth_required: bool

    def digest(self) -> str:
        """The payload digest recomputed from the stored payload."""
        return digest_of(
            self.project_id,
            self.connection_id,
            self.source,
            self.entity,
            self.action_type,
            self.params,
            self.before,
            self.after,
        )


@dataclass(frozen=True)
class ProposalRecord:
    proposal_id: str
    project_id: str
    token_id: str
    idempotency_key: str | None
    rationale: str
    evidence: list[dict[str, Any]]
    created_at: str
    expires_at: str
    actions: tuple[ActionRecord, ...]


@dataclass(frozen=True)
class ChangedSince:
    """A later MIA action applied on the same connection and entity (P24.88): what changed and when."""

    action_id: str
    action_type: str
    applied_at: str

    def as_dict(self) -> dict[str, str]:
        return {"action_id": self.action_id, "action_type": self.action_type, "applied_at": self.applied_at}


@dataclass(frozen=True)
class EntityChange:
    """What MIA's store says about an entity after a live read (P24.88): the later applied action when the
    reader's own project made it, and whether any project made one (U-09: never which one or when)."""

    own: ChangedSince | None = None
    may_have_changed: bool = False

    def as_dict(self) -> dict[str, Any]:
        return {
            "entity_changed_since": None if self.own is None else self.own.as_dict(),
            "entity_may_have_changed": self.may_have_changed,
        }


@dataclass(frozen=True)
class EventRecord:
    event_id: int
    action_id: str
    at: str
    from_status: str | None
    to_status: str
    actor: str
    detail: str | None
    reason_code: str | None = None
    """A rejection's code (P24.12); ``None`` for every other event and for older rejections."""
    read_back: dict[str, Any] | None = None
    """The values the engine read back on this event (P24.28): ``{read_at, fields: [{field, expected, live,
    held}]}``; ``None`` for an event without a read-back and for every event written before revision 0045."""


def _event_record(m: Mapping[str, Any]) -> EventRecord:
    kept = m.get("read_back")
    return EventRecord(**{**m, "read_back": None if kept is None else json.loads(kept)})


def _action(row: Any) -> ActionRecord:
    m = row._mapping
    return ActionRecord(
        action_id=m["action_id"],
        proposal_id=m["proposal_id"],
        seq=int(m["seq"]),
        project_id=m["project_id"],
        connection_id=m["connection_id"],
        source=m["source"],
        entity=m["entity"],
        entity_kind=m["entity_kind"],
        campaign_id=m["campaign_id"],
        action_type=m["action_type"],
        params=json.loads(m["params"]),
        before=json.loads(m["before_state"]),
        after=json.loads(m["after_state"]),
        inverse=json.loads(m["inverse"]),
        warnings=json.loads(m["warnings"]),
        live_read_at=m["live_read_at"],
        payload_digest=m["payload_digest"],
        status=m["status"],
        updated_at=m["updated_at"],
        guardrails=json.loads(m["guardrails"]),
        budget_increase=m["budget_increase"],
        budget_currency=m["budget_currency"],
        reauth_required=bool(m["reauth_required"]),
    )


class ProposalStore:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    # --- write ------------------------------------------------------------------------------------------

    def create(
        self,
        proposal: NewProposal,
        actor: str,
        precheck: Callable[[SAConnection], Sequence[NewAction]] | None = None,
    ) -> None:
        """Write the proposal, its actions in ``pending_approval`` and one audit event per action.

        ``precheck`` runs first in the same transaction and returns the actions to write (it re-checks
        what a concurrent writer may have changed and raises to refuse)."""
        when = iso(proposal.created_at)
        with self._engine.begin() as conn:
            actions = precheck(conn) if precheck is not None else proposal.actions
            conn.execute(
                insert(action_proposals).values(
                    proposal_id=proposal.proposal_id,
                    project_id=proposal.project_id,
                    token_id=proposal.token_id,
                    idempotency_key=proposal.idempotency_key,
                    rationale=proposal.rationale,
                    evidence=dumps(list(proposal.evidence)),
                    created_at=when,
                    expires_at=iso(proposal.expires_at),
                )
            )
            for seq, a in enumerate(actions, start=1):
                conn.execute(
                    insert(proposal_actions).values(
                        action_id=a.action_id,
                        proposal_id=proposal.proposal_id,
                        seq=seq,
                        project_id=proposal.project_id,
                        connection_id=a.connection_id,
                        source=a.source,
                        entity=a.entity,
                        entity_kind=a.entity_kind,
                        campaign_id=a.campaign_id,
                        action_type=a.action_type,
                        params=dumps(a.params),
                        before_state=dumps(a.before),
                        after_state=dumps(a.after),
                        inverse=dumps(a.inverse),
                        warnings=dumps(list(a.warnings)),
                        live_read_at=iso(a.live_read_at),
                        payload_digest=a.payload_digest,
                        status=state_machine.PENDING,
                        updated_at=when,
                        guardrails=dumps(list(a.guardrails)),
                        budget_increase=None if a.budget_increase is None else str(a.budget_increase),
                        budget_currency=a.budget_currency,
                        reauth_required=int(a.reauth_required),
                    )
                )
                self._event(conn, a.action_id, when, None, state_machine.PENDING, actor, "proposed")

    @staticmethod
    def _event(
        conn: SAConnection,
        action_id: str,
        at: str,
        old: str | None,
        new: str,
        actor: str,
        detail: str | None,
        reason_code: str | None = None,
        read_back: Mapping[str, Any] | None = None,
    ) -> None:
        conn.execute(
            insert(action_events).values(
                action_id=action_id,
                at=at,
                from_status=old,
                to_status=new,
                actor=actor,
                detail=detail,
                reason_code=reason_code,
                read_back=None if read_back is None else dumps(read_back),
            )
        )

    def move(
        self,
        conn: SAConnection,
        action_id: str,
        new: str,
        *,
        actor: str,
        now: datetime,
        detail: str | None,
        read_back: Mapping[str, Any] | None = None,
    ) -> str:
        """:meth:`transition` inside the caller's transaction ``conn``; ``read_back`` is kept on the event
        (P24.28)."""
        return self._transition(
            conn, action_id, new, actor=actor, at=iso(now), detail=detail, read_back=read_back
        )

    def transition(
        self,
        action_id: str,
        new: str,
        *,
        actor: str,
        now: datetime,
        detail: str | None = None,
        reason_code: str | None = None,
    ) -> str:
        """Move one action to ``new``; returns the previous status. ``TransitionError`` if not allowed.
        ``reason_code`` is a rejection's code (P24.12), recorded on the event."""
        with self._engine.begin() as conn:
            return self._transition(
                conn, action_id, new, actor=actor, at=iso(now), detail=detail, reason_code=reason_code
            )

    def _transition(
        self,
        conn: SAConnection,
        action_id: str,
        new: str,
        *,
        actor: str,
        at: str,
        detail: str | None,
        reason_code: str | None = None,
        read_back: Mapping[str, Any] | None = None,
    ) -> str:
        current = conn.execute(
            select(proposal_actions.c.status).where(proposal_actions.c.action_id == action_id)
        ).scalar_one_or_none()
        if current is None:
            raise LookupError("unknown action")
        state_machine.check(current, new)
        moved = conn.execute(
            update(proposal_actions)
            .where(proposal_actions.c.action_id == action_id, proposal_actions.c.status == current)
            .values(status=new, updated_at=at)
        )
        if moved.rowcount != 1:  # pragma: no cover - SQLite serializes writers; kept for other engines
            raise state_machine.TransitionError("the action changed status meanwhile")
        self._event(conn, action_id, at, current, new, actor, detail, reason_code, read_back)
        return str(current)

    def note(
        self,
        conn: SAConnection,
        action_id: str,
        *,
        actor: str,
        now: datetime,
        detail: str,
        read_back: Mapping[str, Any] | None = None,
    ) -> None:
        """Append an audit event that does not change the status (e.g. a manual step not verified yet)."""
        current = conn.execute(
            select(proposal_actions.c.status).where(proposal_actions.c.action_id == action_id)
        ).scalar_one()
        self._event(conn, action_id, iso(now), current, current, actor, detail, read_back=read_back)

    def expire_due(self, now: datetime) -> list[str]:
        """Expire every ``pending_approval`` action whose proposal lifetime is over and every
        ``manual_required`` step open for :data:`MANUAL_LIFETIME`; returns their IDs."""
        at = iso(now)
        with self._engine.begin() as conn:
            manual = (
                conn.execute(
                    select(proposal_actions.c.action_id)
                    .where(
                        proposal_actions.c.status == MANUAL,
                        proposal_actions.c.updated_at <= iso(now - MANUAL_LIFETIME),
                    )
                    .order_by(proposal_actions.c.action_id)
                )
                .scalars()
                .all()
            )
            for action_id in manual:
                self._transition(
                    conn,
                    action_id,
                    "expired",
                    actor="system",
                    at=at,
                    detail="the manual step was not verified within 24 hours",
                )
            due = (
                conn.execute(
                    select(proposal_actions.c.action_id)
                    .join(action_proposals, action_proposals.c.proposal_id == proposal_actions.c.proposal_id)
                    .where(
                        proposal_actions.c.status == state_machine.PENDING,
                        action_proposals.c.expires_at <= at,
                    )
                    .order_by(proposal_actions.c.action_id)
                )
                .scalars()
                .all()
            )
            for action_id in due:
                self._transition(
                    conn, action_id, "expired", actor="system", at=at, detail="proposal lifetime ended"
                )
        return [*manual, *due]

    # --- read -------------------------------------------------------------------------------------------

    def by_idempotency_key(self, token_id: str, project_id: str, key: str) -> str | None:
        with self._engine.connect() as conn:
            return conn.execute(
                select(action_proposals.c.proposal_id).where(
                    action_proposals.c.token_id == token_id,
                    action_proposals.c.project_id == project_id,
                    action_proposals.c.idempotency_key == key,
                )
            ).scalar_one_or_none()

    def action(self, action_id: str, conn: SAConnection | None = None) -> ActionRecord | None:
        if conn is None:
            with self._engine.connect() as own:
                return self.action(action_id, own)
        row = conn.execute(select(proposal_actions).where(proposal_actions.c.action_id == action_id)).first()
        return None if row is None else _action(row)

    def get(self, proposal_id: str) -> ProposalRecord | None:
        with self._engine.connect() as conn:
            row = conn.execute(
                select(action_proposals).where(action_proposals.c.proposal_id == proposal_id)
            ).first()
            if row is None:
                return None
            actions = conn.execute(
                select(proposal_actions)
                .where(proposal_actions.c.proposal_id == proposal_id)
                .order_by(proposal_actions.c.seq)
            ).all()
        return self._proposal(row, actions)

    @staticmethod
    def _proposal(row: Any, actions: Iterable[Any]) -> ProposalRecord:
        m = row._mapping
        return ProposalRecord(
            proposal_id=m["proposal_id"],
            project_id=m["project_id"],
            token_id=m["token_id"],
            idempotency_key=m["idempotency_key"],
            rationale=m["rationale"],
            evidence=json.loads(m["evidence"]),
            created_at=m["created_at"],
            expires_at=m["expires_at"],
            actions=tuple(_action(a) for a in actions),
        )

    def recent(
        self,
        projects: Collection[str] | None,
        statuses: Collection[str] | None,
        limit: int,
        before: str | None = None,
    ) -> list[ProposalRecord] | None:
        """Newest proposals first, of ``projects`` (``None`` = all) having an action in ``statuses``.

        ``before`` is a proposal ID: only the proposals listed after it in this order (P24.21, the next
        page). ``None`` when that proposal does not exist in ``projects``.
        """
        query = select(action_proposals)
        if before is not None:
            where = action_proposals.c.proposal_id == before
            if projects is not None:  # a cursor of another project is unknown here (U-09)
                where = and_(where, action_proposals.c.project_id.in_(sorted(projects)))
            with self._engine.connect() as conn:
                anchor = conn.execute(select(action_proposals.c.created_at).where(where)).first()
            if anchor is None:
                return None
            at = anchor._mapping["created_at"]
            query = query.where(
                or_(
                    action_proposals.c.created_at < at,
                    and_(action_proposals.c.created_at == at, action_proposals.c.proposal_id < before),
                )
            )
        if projects is not None:
            query = query.where(action_proposals.c.project_id.in_(sorted(projects)))
        if statuses is not None:
            having = select(proposal_actions.c.proposal_id).where(
                proposal_actions.c.status.in_(sorted(statuses))
            )
            query = query.where(action_proposals.c.proposal_id.in_(having))
        query = query.order_by(action_proposals.c.created_at.desc(), action_proposals.c.proposal_id.desc())
        with self._engine.connect() as conn:
            rows = conn.execute(query.limit(limit)).all()
            ids = [r._mapping["proposal_id"] for r in rows]
            actions = conn.execute(
                select(proposal_actions)
                .where(proposal_actions.c.proposal_id.in_(ids))
                .order_by(proposal_actions.c.proposal_id, proposal_actions.c.seq)
            ).all()
        grouped: dict[str, list[Any]] = {}
        for a in actions:
            grouped.setdefault(a._mapping["proposal_id"], []).append(a)
        return [self._proposal(r, grouped.get(r._mapping["proposal_id"], [])) for r in rows]

    def events(self, action_ids: Collection[str]) -> list[EventRecord]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                select(action_events)
                .where(action_events.c.action_id.in_(sorted(action_ids)))
                .order_by(action_events.c.event_id)
            ).all()
        return [_event_record(dict(r._mapping)) for r in rows]

    def changed_since(
        self,
        connection_id: str,
        entity: str,
        after: datetime | str,
        exclude: str,
        project_id: str,
        conn: SAConnection | None = None,
    ) -> EntityChange:
        """Whether an action on ``connection_id`` and ``entity``, other than ``exclude``, is applied (fully,
        partly or by reconciliation) with an applied event later than ``after`` (P24.88).

        Only the newest one proposed in ``project_id`` is named. The entity can have moved between projects,
        so one of another project sets ``may_have_changed`` alone: its ID, type and time stay in that
        project (U-09). MIA's own store only: no platform call, so a change made outside MIA is not seen."""
        if conn is None:
            with self._engine.connect() as own:
                return self.changed_since(connection_id, entity, after, exclude, project_id, own)
        since = after if isinstance(after, str) else iso(after)
        applied = sorted(APPLIED_STATUSES)
        later = (
            select(proposal_actions.c.action_id, proposal_actions.c.action_type, action_events.c.at)
            .join(action_events, action_events.c.action_id == proposal_actions.c.action_id)
            .join(action_proposals, action_proposals.c.proposal_id == proposal_actions.c.proposal_id)
            .where(
                proposal_actions.c.connection_id == connection_id,
                proposal_actions.c.entity == entity,
                proposal_actions.c.action_id != exclude,
                proposal_actions.c.status.in_(applied),
                action_events.c.to_status.in_(applied),
                action_events.c.at > since,
            )
            .order_by(action_events.c.at.desc(), action_events.c.event_id.desc())
            .limit(1)
        )
        row = conn.execute(later.where(action_proposals.c.project_id == project_id)).first()
        if row is None:
            elsewhere = conn.execute(later.where(action_proposals.c.project_id != project_id)).first()
            return EntityChange(None, elsewhere is not None)
        m = row._mapping
        return EntityChange(ChangedSince(m["action_id"], m["action_type"], m["at"]), True)

    def blocking(
        self, source: str, connection_id: str, entity: str, conn: SAConnection | None = None
    ) -> list[str]:
        """Actions on the entity whose outcome is not known yet (``dispatching`` / ``unknown``)."""
        if conn is None:
            with self._engine.connect() as own:
                return self.blocking(source, connection_id, entity, own)
        return list(
            conn.execute(
                select(proposal_actions.c.action_id).where(
                    proposal_actions.c.source == source,
                    proposal_actions.c.connection_id == connection_id,
                    proposal_actions.c.entity == entity,
                    proposal_actions.c.status.in_(sorted(state_machine.OUTCOME_UNKNOWN)),
                )
            ).scalars()
        )


def pending_counts(engine: Engine, projects: Collection[str] | None, now: datetime) -> dict[str, int]:
    """Actions awaiting approval (and not past their proposal's lifetime) per project."""
    query = (
        select(proposal_actions.c.project_id, func.count())
        .join(action_proposals, action_proposals.c.proposal_id == proposal_actions.c.proposal_id)
        .where(
            and_(
                proposal_actions.c.status == state_machine.PENDING,
                action_proposals.c.expires_at > iso(now),
            )
        )
        .group_by(proposal_actions.c.project_id)
    )
    if projects is not None:
        query = query.where(proposal_actions.c.project_id.in_(sorted(projects)))
    with engine.connect() as conn:
        return {str(p): int(n) for p, n in conn.execute(query).all()}
