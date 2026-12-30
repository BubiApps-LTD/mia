# SPDX-License-Identifier: AGPL-3.0-only

"""Approval service: the single path from a panel approval to the executor (P9.03, U-02, S-05).

docs/writes/approval-engine.md. The panel (P9.04) calls :meth:`ApprovalService.approve` for one action after
the user reviewed it (and re-authenticated for a high-risk action); that writes one **approval**: bound to
the action's payload digest, carrying the panel session and the approval time, signed with an HMAC under
the installation's approval key (kept in the vault). :meth:`ApprovalService.execute` then:

1. verifies the signature and that the stored payload still hashes to the bound digest;
2. refuses, without using the approval, while another action on the entity has an unknown outcome;
3. **consumes** the approval (single use: a second call changes nothing and calls no API);
4. checks again the project binding (U-09), the connection (still active, writes still enabled: its write
   credential exists, D-13), the master switch and the enablement;
5. reads the live state again and compares only the touched fields plus ``status``: a difference is
   ``stale`` (nothing sent); the spec re-plans on the fresh state and the guardrails run again with the
   reservation of every other pending, in-flight and recently applied action;
6. writes the durable **dispatch intent**, which is also the entity's lock, and moves the action to
   ``dispatching`` in the same transaction;
7. calls the executor once (no retry); a timeout, lost response or unexpected error is ``unknown``;
8. **reads back** the touched fields: ``applied`` / ``partially_applied`` / ``failed``, and releases the lock.

:meth:`ApprovalService.reconcile` (on startup and periodically) settles ``dispatching`` actions of a stopped
process and ``unknown`` actions with a live read (``reconciled_*``) and fails an approved action whose
approval was consumed but which never got a dispatch intent (nothing was sent). Every status change is a
row of the append-only ``action_events``; approvals and dispatch intents cannot be deleted or rewritten.

**Manual application fallback (P9.10):** an action the platform does not allow over its API is
``manual_required``; nothing was sent and its lock is released. :meth:`ApprovalService.manual_link` gives
the direct link into the platform UI, the user applies the change there, and
:meth:`ApprovalService.verify_manual` reads the live state back: every changed field as expected is
``applied`` (actor the panel session), otherwise the step stays open and the read-back is audited.
:meth:`ApprovalService.dismiss_manual` closes the step as ``cancelled``; an open step expires after 24 hours.
The send-nothing part of the fallback lives in ``mia.actions.manual`` (P17.25), which MCP reaches too.
MIA never sends anything for a manual step.
"""

import hashlib
import hmac
import secrets
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import partial
from typing import Any, Final

import anyio.to_thread
from sqlalchemy import Connection as SAConnection
from sqlalchemy import Engine, false, insert, select, update
from sqlalchemy.exc import IntegrityError

from mia.actions import catalog, executor, state_machine
from mia.actions.dispatch import Dispatcher, DispatchRequest
from mia.actions.guardrails import GuardrailStore, GuardrailViolation, Planned, evaluate, reservation
from mia.actions.manual import (
    APPLIED_FIELD,
    ENGINE_ACTOR,
    NOT_APPLIED_FIELD,
    NOT_CONFIRMED_FIELD,
    STALENESS_CHECK,
    ManualLink,
    ManualSteps,
    Outcome,
    compare,
    field_outcomes,
    kept_read_back,
    reason_detail,
    short,
)
from mia.actions.manual import GUARDRAIL_PREFIX as GUARDRAIL_PREFIX  # re-exported (P24.49)
from mia.actions.platforms import WRITE_SPECS
from mia.actions.proposals import STATUS_FIELD, Assignment, LiveRead, assigned
from mia.actions.spec import ActionRejectedError, Impact, WriteSpecs
from mia.actions.store import ActionRecord, ProposalStore, dumps, iso, plain
from mia.connectors.base.live import EntityNotFoundError, LiveEntity
from mia.memory.screen import MemoryScreenError, screen_secrets
from mia.state.connections import writes_enabled
from mia.state.projects import ProjectStore
from mia.state.schema import action_approvals, action_dispatches, proposal_actions
from mia.vault import REDACTOR, Redactor

KEY_BYTES: Final = 32
SYSTEM: Final = ENGINE_ACTOR

ApprovalKey = Callable[[], bytes]
"""The installation's approval HMAC key (32 bytes); the app keeps it as a vault record."""


class ApprovalError(ValueError):
    """The approval or execution request is refused; nothing changed. The message is safe to show."""


class RejectTextError(ApprovalError):
    """A rejection's text holds a stored credential or a credential shape; nothing changed (P24 review r2).

    The text is kept on the audit event that ``actions_get`` returns to read tokens, so it is refused like a
    held memory write's rejection note. The message never repeats the text."""


REJECT_TEXT_REFUSED: Final = (
    "the rejection text holds a stored credential or a credential shape (key, token, password); "
    "remove it and reject again, and rotate the credential if it was pasted anywhere"
)

WRITES_OFF: Final = "ad account changes are off: nothing was approved; turn them on in Guardrails first"
"""The refusal of an approval while the master switch is off (P24.50); the action stays pending."""


@dataclass(frozen=True)
class _Approval:
    approval_id: str
    action_id: str
    payload_digest: str
    session_id: str
    approved_at: str
    reauthenticated: bool
    signature: str
    consumed_at: str | None


def sign(
    key: bytes,
    approval_id: str,
    action_id: str,
    payload_digest: str,
    session_id: str,
    approved_at: str,
    reauthenticated: bool,
) -> str:
    """Hex HMAC-SHA256 of an approval's fixed fields under the installation's approval key."""
    message = dumps([approval_id, action_id, payload_digest, session_id, approved_at, bool(reauthenticated)])
    return hmac.new(key, message.encode(), hashlib.sha256).hexdigest()


def _write_lock(conn: SAConnection) -> None:
    """Take the SQLite write lock now (a write statement that changes no row): a deferred transaction
    otherwise reads a snapshot that another writer may change before this one writes."""
    conn.execute(update(action_dispatches).where(false()).values(released_at=action_dispatches.c.released_at))


def stale_read(action: ActionRecord, live: LiveEntity, changed: list[str]) -> dict[str, Any]:
    """The live read a staleness refusal keeps on its event (P24.49): for every field the action was to
    set and every touched field that changed on the platform since the proposal, the value MIA read then
    (expected), the value read now (live) and ``held`` (true when it is still the value of proposal time).
    A proposed field that did not change is kept too (P24.74), so the panel shows its live value instead
    of 'Not read'. Nothing was sent; platform data as read (U-01)."""
    fields = sorted(set(action.after) | set(changed))
    now = plain({f: live.fields.get(f) for f in fields})
    before = plain({f: action.before.get(f) for f in fields})
    return {
        "read_at": iso(live.read_at),
        "check": STALENESS_CHECK,
        "fields": [
            {"field": f, "expected": before[f], "live": now[f], "held": now[f] == before[f]} for f in fields
        ],
    }


class ApprovalService:
    """Approves, executes and reconciles write actions over ``state.sqlite``."""

    def __init__(
        self,
        state: Callable[[], Engine | None],
        live_read: LiveRead,
        assignment: Assignment,
        dispatcher: Dispatcher,
        key: ApprovalKey,
        *,
        specs: WriteSpecs = WRITE_SPECS,
        clock: Callable[[], datetime] | None = None,
        ui_link: ManualLink | None = None,
        matchers: Callable[[], Iterable[Redactor]] | None = None,
    ) -> None:
        self._state = state
        self._matchers = matchers or (lambda: (REDACTOR,))
        """The stored credential values a rejection text is screened against (the app adds the vault's)."""
        self._ui_link = ui_link
        self._live_read = live_read
        self._assignment = assignment
        self._dispatcher = dispatcher
        self._key = key
        self._specs = specs
        self._clock = clock or (lambda: datetime.now(UTC))
        self._in_flight: set[str] = set()
        """Actions this service is executing now; reconciliation leaves them alone."""

    # --- plumbing ---------------------------------------------------------------------------------------

    def _engine(self) -> Engine:
        engine = self._state()
        if engine is None:
            raise ApprovalError("MIA is starting; try again in a moment")
        return engine

    def _store(self) -> ProposalStore:
        return ProposalStore(self._engine())

    def _signing_key(self) -> bytes:
        key = self._key()
        if len(key) != KEY_BYTES:
            raise ApprovalError("the approval key is not available")
        return key

    @staticmethod
    def _approval_row(row: Any) -> _Approval:
        m = row._mapping
        return _Approval(
            approval_id=m["approval_id"],
            action_id=m["action_id"],
            payload_digest=m["payload_digest"],
            session_id=m["session_id"],
            approved_at=m["approved_at"],
            reauthenticated=bool(m["reauthenticated"]),
            signature=m["signature"],
            consumed_at=m["consumed_at"],
        )

    def _approval(self, approval_id: str) -> _Approval | None:
        with self._engine().connect() as conn:
            row = conn.execute(
                select(action_approvals).where(action_approvals.c.approval_id == approval_id)
            ).first()
        return None if row is None else self._approval_row(row)

    def approval_of(self, action_id: str) -> str | None:
        """The approval ID of an action, if it was approved."""
        with self._engine().connect() as conn:
            return conn.execute(
                select(action_approvals.c.approval_id).where(action_approvals.c.action_id == action_id)
            ).scalar_one_or_none()

    def _move(
        self,
        action_id: str,
        old: str,
        new: str,
        detail: str,
        *,
        release: bool = False,
        read_back: Mapping[str, Any] | None = None,
    ) -> Outcome:
        """Move ``action_id`` from ``old`` to ``new`` (and release its entity lock) in one transaction;
        ``read_back`` (P24.28) is kept on the event."""
        store, now = self._store(), self._clock()
        with self._engine().begin() as conn:
            current = conn.execute(
                select(proposal_actions.c.status).where(proposal_actions.c.action_id == action_id)
            ).scalar_one()
            if current != old:
                return Outcome(action_id, str(current), "the action changed status meanwhile")
            store.move(conn, action_id, new, actor=SYSTEM, now=now, detail=short(detail), read_back=read_back)
            if release:
                self._release(conn, action_id, new, now)
        return Outcome(action_id, new, detail)

    @staticmethod
    def _release(conn: SAConnection, action_id: str, outcome: str, now: datetime) -> None:
        conn.execute(
            update(action_dispatches)
            .where(action_dispatches.c.action_id == action_id, action_dispatches.c.released_at.is_(None))
            .values(released_at=iso(now), outcome=outcome)
        )

    # --- approve / reject (panel only) ----------------------------------------------------------------------

    def approve(
        self,
        action_id: str,
        *,
        session_id: str,
        reauthenticated: bool = False,
        review_digest: str | None = None,
    ) -> str:
        """Record the panel approval of one pending action; returns the approval ID.

        ``reauthenticated`` says the panel confirmed the user's password or TOTP for this approval; an
        action marked ``reauth_required`` cannot be approved without it. ``review_digest`` marks an approval
        given on the single-use review page an agent's ``actions_review_link`` opened (P17.27, ADR-0044): it
        always needs ``reauthenticated``, whatever the action's risk, and the action's payload digest must
        still be the one the link was made for."""
        if not isinstance(session_id, str) or not session_id:
            raise ApprovalError("an approval needs the panel session")
        if review_digest is not None and reauthenticated is not True:
            raise ApprovalError("an approval from a review link needs re-authentication (password or TOTP)")
        self.check_writes_on()
        key = self._signing_key()
        store, now = self._store(), self._clock()
        store.expire_due(now)
        approval_id = f"apr_{secrets.token_hex(12)}"
        approved_at = iso(now)
        with self._engine().begin() as conn:
            action = store.action(action_id, conn)
            if action is None:
                raise ApprovalError("unknown action")
            if action.status != state_machine.PENDING:
                raise ApprovalError(f"the action is {action.status}; only a pending action can be approved")
            if action.reauth_required and not reauthenticated:
                raise ApprovalError("this action needs re-authentication (password or TOTP) before approval")
            digest = action.digest()
            if not hmac.compare_digest(digest, action.payload_digest):
                raise ApprovalError("the action's payload does not match its digest")
            if review_digest is not None and not hmac.compare_digest(digest, review_digest):
                raise ApprovalError("the action changed after the review link was made")
            conn.execute(
                insert(action_approvals).values(
                    approval_id=approval_id,
                    action_id=action_id,
                    payload_digest=digest,
                    session_id=session_id,
                    approved_at=approved_at,
                    reauthenticated=int(reauthenticated),
                    signature=sign(
                        key, approval_id, action_id, digest, session_id, approved_at, reauthenticated
                    ),
                )
            )
            store.move(
                conn,
                action_id,
                "approved",
                actor=f"panel:{session_id}",
                now=now,
                detail=f"approval {approval_id}"
                + (" (re-authenticated)" if reauthenticated else "")
                + (" from a review link" if review_digest is not None else ""),
            )
        return approval_id

    def check_writes_on(self) -> None:
        """Refuse an approval while the master switch is off (P24.50): nothing is approved and the action
        stays ``pending_approval``, so the user can approve it once ad account changes are on. Execute
        checks the switch again (S-05)."""
        if not GuardrailStore(self._engine(), self._clock).settings().master_switch:
            raise ApprovalError(WRITES_OFF)

    def check_signing_key(self) -> None:
        """Load the approval key before a single-use review link is spent (P24.98): between ``mia rotate-key``
        and the restart the vault raises ``KeyMismatchError``, and the link stays usable."""
        self._signing_key()

    def reject(
        self,
        action_id: str,
        *,
        session_id: str,
        reason: str | None = None,
        reason_code: str | None = None,
    ) -> None:
        """Reject one pending action in the panel, with one of :data:`catalog.REJECT_CODES` and optional
        text (P24.12; ``other`` needs text). The code and the text land on the audit event the agent reads."""
        if not isinstance(session_id, str) or not session_id:
            raise ApprovalError("a rejection needs the panel session")
        text = reason.strip() if isinstance(reason, str) else ""
        if reason_code is not None and reason_code not in catalog.REJECT_CODES:
            raise ApprovalError(f"the reason code must be one of {', '.join(catalog.REJECT_CODES)}")
        if reason_code == catalog.REJECT_CODE_OTHER and not text:
            raise ApprovalError("a rejection with the code other needs a text")
        if len(text) > catalog.REJECT_TEXT_MAX:
            raise ApprovalError(f"the rejection text is longer than {catalog.REJECT_TEXT_MAX} characters")
        self.check_reject_text(text)
        store = self._store()
        action = store.action(action_id)
        if action is None:
            raise ApprovalError("unknown action")
        try:
            store.transition(
                action_id,
                "rejected",
                actor=f"panel:{session_id}",
                now=self._clock(),
                detail=short(text) if text else catalog.REJECT_DEFAULT_DETAIL,
                reason_code=reason_code,
            )
        except state_machine.TransitionError:
            raise ApprovalError(
                f"the action is {action.status}; only a pending action can be rejected"
            ) from None

    def check_reject_text(self, reason: str | None) -> None:
        """Raise :class:`RejectTextError` when ``reason`` holds a stored credential or a credential shape
        (P24 review r2): a caller that must not spend anything first (a single-use link) checks before."""
        text = reason.strip() if isinstance(reason, str) else ""
        if not text:
            return
        try:
            screen_secrets("reason", text, matchers=tuple(self._matchers()))
        except MemoryScreenError:
            raise RejectTextError(REJECT_TEXT_REFUSED) from None

    # --- execute ------------------------------------------------------------------------------------------

    async def execute(self, approval_id: str) -> Outcome:
        """Execute the action bound to ``approval_id``: the only caller of the executor (U-02)."""
        approval = await anyio.to_thread.run_sync(self._verified, approval_id)
        action_id = approval.action_id
        if action_id in self._in_flight:
            raise ApprovalError("this action is being executed")
        self._in_flight.add(action_id)
        try:
            ready = await anyio.to_thread.run_sync(self._consume, approval)
            if isinstance(ready, Outcome):
                return ready
            prepared = await self._prepare(ready, approval)
            if isinstance(prepared, Outcome):
                return prepared
            sent = await executor.execute(self._dispatcher, prepared)
            return await self._settle(ready, sent.result, sent.detail)
        finally:
            self._in_flight.discard(action_id)

    def _verified(self, approval_id: str) -> _Approval:
        approval = self._approval(approval_id) if isinstance(approval_id, str) else None
        if approval is None:
            raise ApprovalError("unknown approval")
        expected = sign(
            self._signing_key(),
            approval.approval_id,
            approval.action_id,
            approval.payload_digest,
            approval.session_id,
            approval.approved_at,
            approval.reauthenticated,
        )
        if not hmac.compare_digest(expected, approval.signature):
            raise ApprovalError("the approval's signature does not verify; nothing was executed")
        action = self._store().action(approval.action_id)
        if action is None:  # pragma: no cover - a foreign key keeps the action
            raise ApprovalError("unknown action")
        digest = action.digest()
        if not (
            hmac.compare_digest(digest, action.payload_digest)
            and hmac.compare_digest(digest, approval.payload_digest)
        ):
            raise ApprovalError("the approval is not bound to this action's payload; nothing was executed")
        return approval

    def _consume(self, approval: _Approval) -> ActionRecord | Outcome:
        """Use the approval once; an :class:`Outcome` when there is nothing (more) to execute."""
        store, now = self._store(), self._clock()
        with self._engine().begin() as conn:
            action = store.action(approval.action_id, conn)
            assert action is not None  # noqa: S101 - checked by _verified, rows are never deleted
            if (
                approval.consumed_at is not None
                or conn.execute(
                    select(action_approvals.c.consumed_at).where(
                        action_approvals.c.approval_id == approval.approval_id
                    )
                ).scalar_one()
                is not None
            ):
                return Outcome(action.action_id, action.status, "the approval was already used")
            if action.status != "approved":
                return Outcome(action.action_id, action.status, "the action is not waiting for execution")
            others = [
                a
                for a in store.blocking(action.source, action.connection_id, action.entity, conn)
                if a != action.action_id
            ]
            if others:
                raise ApprovalError(
                    "another action on this entity has an unknown outcome; "
                    "execute again once it is reconciled"
                )
            conn.execute(
                update(action_approvals)
                .where(
                    action_approvals.c.approval_id == approval.approval_id,
                    action_approvals.c.consumed_at.is_(None),
                )
                .values(consumed_at=iso(now))
            )
        return action

    def _static_recheck(self, action: ActionRecord) -> str | None:
        """Project, connection, binding (U-09), master switch and enablement again; the refusal or None."""
        engine = self._engine()
        snapshot = ProjectStore(engine).snapshot()
        if snapshot.project(action.project_id) is None:
            return "the project no longer exists"
        connection = next((c for c in snapshot.connections if c.connection_id == action.connection_id), None)
        if connection is None:
            return "the connection no longer exists"
        bound = {b.connection_id for b in snapshot.bindings if b.project_id == action.project_id}
        if action.connection_id not in bound and connection.owner_project_id != action.project_id:
            return "the connection is no longer bound to the project"
        if connection.status != "active":
            return f"the connection is {connection.status}"
        if not writes_enabled(engine, action.connection_id):
            return "writes are no longer enabled for the connection (no write credential, D-13)"
        if not assigned(
            snapshot,
            self._assignment,
            action.project_id,
            action.connection_id,
            action.source,
            action.campaign_id,
        ):
            return "the campaign is no longer assigned to this project"
        try:
            GuardrailStore(engine, self._clock).settings().check_enabled(action.source, action.action_type)
        except GuardrailViolation as exc:
            return f"{GUARDRAIL_PREFIX}{exc}"
        if (action.source, action.action_type) not in self._specs:
            return f"{action.action_type} on {action.source} is not supported by this version"
        return None

    async def _prepare(self, action: ActionRecord, approval: _Approval) -> DispatchRequest | Outcome:
        """Re-checks, staleness, guardrails, then the dispatch intent; an :class:`Outcome` if refused."""

        def fail(detail: str, status: str = "failed", read_back: Mapping[str, Any] | None = None) -> Outcome:
            return self._move(
                action.action_id, "approved", status, f"{detail}; nothing was sent", read_back=read_back
            )

        refusal = await anyio.to_thread.run_sync(self._static_recheck, action)
        if refusal is not None:
            return await anyio.to_thread.run_sync(fail, refusal)
        try:
            live = await self._live_read(action.connection_id, action.source, action.entity)
        except EntityNotFoundError:
            return await anyio.to_thread.run_sync(fail, "the entity is no longer in the account")
        except Exception as exc:
            return await anyio.to_thread.run_sync(fail, f"the live read failed ({type(exc).__name__})")
        if (
            action.entity_kind != "campaign"
            and str(live.fields.get("campaign_id") or "") != action.campaign_id
        ):
            return await anyio.to_thread.run_sync(fail, "the entity moved to another campaign", "stale")
        _, changed = compare(action.before, live.fields)
        if changed:
            return await anyio.to_thread.run_sync(
                partial(
                    fail,
                    f"changed on the platform since the proposal: {', '.join(changed)}",
                    "stale",
                    stale_read(action, live, changed),
                )
            )
        spec = self._specs[(action.source, action.action_type)]
        try:
            change = spec.plan(action.entity_kind, action.params, live)
        except ActionRejectedError as exc:
            return await anyio.to_thread.run_sync(fail, f"the platform constraint refuses it: {exc}")
        touched = set((*change.touched, STATUS_FIELD))
        # a read-only field an older version did not record yet is no difference (P24 review r2)
        recorded = set(action.before)
        touched -= set(change.read_only) - recorded
        if plain(dict(change.after)) != action.after or touched != recorded:
            return await anyio.to_thread.run_sync(
                fail, "the planned change differs from the proposal", "stale"
            )
        return await anyio.to_thread.run_sync(self._intent, action, approval, change.impact, live)

    def _dynamic_refusal(
        self, action: ActionRecord, impact: Impact, conn: SAConnection, now: datetime
    ) -> str | None:
        """The guardrails with the reservation and the entity's in-flight actions, inside ``conn``."""
        rules = GuardrailStore(self._engine(), self._clock).settings(conn)
        verdict = evaluate(
            rules,
            [
                Planned(
                    action.connection_id,
                    action.source,
                    action.action_type,
                    action.entity,
                    action.entity_kind,
                    impact,
                )
            ],
            reservation(conn, now, exclude={action.action_id}),
        )[0]
        if isinstance(verdict, GuardrailViolation):
            return f"{GUARDRAIL_PREFIX}{verdict}"
        if [
            a
            for a in self._store().blocking(action.source, action.connection_id, action.entity, conn)
            if a != action.action_id
        ]:
            return "another action on this entity is in flight"
        return None

    def _intent(
        self, action: ActionRecord, approval: _Approval, impact: Impact, live: LiveEntity
    ) -> DispatchRequest | Outcome:
        """Binding, guardrails with the reservation, then the dispatch intent and lock, in one transaction.

        The transaction takes the state write lock first, so no binding, connection or setting change can
        commit between the recheck and the intent: the static checks (the project binding above all, U-09)
        run again here, after the awaited live read, and decide on the state the dispatch is recorded in."""
        store, now = self._store(), self._clock()
        key = f"mia-{action.action_id}"
        try:
            with self._engine().begin() as conn:
                _write_lock(conn)
                current = store.action(action.action_id, conn)
                if current is None or current.status != "approved":  # pragma: no cover - moved meanwhile
                    return Outcome(
                        action.action_id, current.status if current else "unknown", "moved meanwhile"
                    )
                refusal = self._static_recheck(action) or self._dynamic_refusal(action, impact, conn, now)
                if refusal is not None:
                    store.move(
                        conn,
                        action.action_id,
                        "failed",
                        actor=SYSTEM,
                        now=now,
                        detail=short(f"{refusal}; nothing was sent"),
                    )
                    return Outcome(action.action_id, "failed", refusal)
                conn.execute(
                    insert(action_dispatches).values(
                        action_id=action.action_id,
                        approval_id=approval.approval_id,
                        source=action.source,
                        connection_id=action.connection_id,
                        entity=action.entity,
                        idempotency_key=key,
                        intent_at=iso(now),
                    )
                )
                store.move(
                    conn,
                    action.action_id,
                    "dispatching",
                    actor=SYSTEM,
                    now=now,
                    detail=f"dispatch intent {key}; live state checked at {iso(live.read_at)}",
                )
        except IntegrityError:  # the entity lock is held by another dispatch
            return self._move(
                action.action_id,
                "approved",
                "failed",
                "another action on this entity is in flight; nothing was sent",
            )
        return DispatchRequest(
            action_id=action.action_id,
            connection_id=action.connection_id,
            source=action.source,
            entity=action.entity,
            entity_kind=action.entity_kind,
            action_type=action.action_type,
            params=action.params,
            after=action.after,
            idempotency_key=key,
        )

    async def _moved(
        self,
        action_id: str,
        old: str,
        new: str,
        detail: str,
        *,
        release: bool = False,
        read_back: Mapping[str, Any] | None = None,
    ) -> Outcome:
        return await anyio.to_thread.run_sync(
            partial(self._move, action_id, old, new, detail, release=release, read_back=read_back)
        )

    async def _settle(self, action: ActionRecord, result: str, detail: str | None) -> Outcome:
        """The executor's result, then the read-back; releases the entity lock once the outcome is known."""
        aid = action.action_id
        if result == "rejected":
            return await self._moved(
                aid, "dispatching", "failed", f"the platform refused it: {detail}", release=True
            )
        if result == "manual_required":
            return await self._moved(
                aid, "dispatching", "manual_required", f"apply it in the platform UI: {detail}", release=True
            )
        if result == "unknown":
            return await self._moved(aid, "dispatching", "unknown", f"outcome unknown, not retried: {detail}")
        try:
            live = await self._live_read(action.connection_id, action.source, action.entity)
        except Exception as exc:  # sent but not verified: reconcile later
            failure = type(exc).__name__
        else:
            status, note, kept = self._verdict(action, live, "")
            return await self._moved(aid, "dispatching", status, note, release=True, read_back=kept)
        return await self._moved(aid, "dispatching", "unknown", f"sent, but the read-back failed ({failure})")

    @staticmethod
    def _verdict(action: ActionRecord, live: LiveEntity, prefix: str) -> tuple[str, str, dict[str, Any]]:
        """(status, audit detail, the read-back kept on the event, P24.28) of a read-back."""
        status, note = ApprovalService._outcome(action, live, prefix)
        return status, note, kept_read_back(action, live)

    @staticmethod
    def _outcome(action: ActionRecord, live: LiveEntity, prefix: str) -> tuple[str, str]:
        outcomes = field_outcomes(action, kept_read_back(action, live))
        applied = [f for f, o in sorted(outcomes.items()) if o == APPLIED_FIELD]
        unconfirmed = [f for f, o in sorted(outcomes.items()) if o == NOT_CONFIRMED_FIELD]
        differing = [f for f, o in sorted(outcomes.items()) if o == NOT_APPLIED_FIELD]
        when = iso(live.read_at)
        if not differing:
            return f"{prefix}applied", f"read-back at {when} matches every changed field"
        if unconfirmed:
            # the changed values were read through another resource or strategy (a campaign moved to another
            # budget that already held the amount): nothing is confirmed on the entity MIA wrote to, so the
            # note lists no field as applied and the action log publishes none of them (P11 review r2)
            moved = [f for f in differing if action.before.get(f) == action.after[f]]
            return (
                f"{prefix}partially_applied",
                f"read-back at {when}: applied none; not applied {', '.join(differing)}; "
                f"{', '.join(unconfirmed)} read through the moved {', '.join(moved)}, not confirmed",
            )
        if applied:
            return (
                f"{prefix}partially_applied",
                f"read-back at {when}: applied {', '.join(applied)}; not applied {', '.join(differing)}",
            )
        return f"{prefix}failed", f"read-back at {when}: not applied ({', '.join(differing)})"

    # --- manual application fallback (P9.10) ---------------------------------------------------------------

    def _steps(self) -> ManualSteps:
        """The send-nothing manual-step code (``mia.actions.manual``, shared with MCP since P17.25)."""
        return ManualSteps(self._engine, self._clock, self._ui_link, ApprovalError)

    async def manual_link(self, action_id: str) -> str | None:
        """The direct link that opens a ``manual_required`` action's entity in the platform UI, if known."""
        return await self._steps().link(action_id)

    async def verify_manual(self, action_id: str, *, session_id: str) -> Outcome:
        """Read back a change the user applied in the platform UI; ``applied`` when every field holds.

        Nothing is sent. A read-back that does not match yet (or fails) keeps the step open and is audited."""
        if not isinstance(session_id, str) or not session_id:
            raise ApprovalError("a verification needs the panel session")
        return await self._steps().verify(action_id, actor=f"panel:{session_id}", read=self._live_read)

    def dismiss_manual(self, action_id: str, *, session_id: str, reason: str | None = None) -> Outcome:
        """Close a manual step the user will not apply (``cancelled``); nothing was or will be sent."""
        if not isinstance(session_id, str) or not session_id:
            raise ApprovalError("closing a manual step needs the panel session")
        detail = reason_detail(reason, "not applied; closed in the panel")
        return self._steps().dismiss(action_id, actor=f"panel:{session_id}", detail=detail)

    # --- reconciliation -----------------------------------------------------------------------------------

    async def reconcile(self) -> list[Outcome]:
        """Settle every action whose outcome is not known, with a live read; never re-sends anything."""
        rows = await anyio.to_thread.run_sync(self._open_actions)
        out: list[Outcome] = []
        for action, has_intent, consumed in rows:
            aid = action.action_id
            if aid in self._in_flight:
                continue
            if action.status == "approved":
                if consumed and not has_intent:
                    note = "execution stopped before the dispatch intent; nothing was sent"
                    out.append(await self._moved(aid, "approved", "failed", note))
                continue
            if action.status == "dispatching":
                note = "execution stopped during dispatch; outcome unknown"
                moved = await self._moved(aid, "dispatching", "unknown", note)
                if moved.status != "unknown":  # pragma: no cover - moved meanwhile
                    continue
            try:
                live = await self._live_read(action.connection_id, action.source, action.entity)
            except Exception as exc:  # still unknown; the next run tries again
                out.append(Outcome(aid, "unknown", f"live read failed ({type(exc).__name__})"))
                continue
            status, note, kept = self._verdict(action, live, "reconciled_")
            out.append(await self._moved(aid, "unknown", status, note, release=True, read_back=kept))
        return out

    def _open_actions(self) -> list[tuple[ActionRecord, bool, bool]]:
        """(action, has a dispatch intent, approval consumed) of approved, dispatching and unknown actions."""
        store = self._store()
        with self._engine().connect() as conn:
            ids = (
                conn.execute(
                    select(proposal_actions.c.action_id)
                    .where(proposal_actions.c.status.in_(["approved", "dispatching", "unknown"]))
                    .order_by(proposal_actions.c.updated_at, proposal_actions.c.action_id)
                )
                .scalars()
                .all()
            )
            out: list[tuple[ActionRecord, bool, bool]] = []
            for action_id in ids:
                action = store.action(action_id, conn)
                assert action is not None  # noqa: S101 - rows are never deleted
                intent = conn.execute(
                    select(action_dispatches.c.action_id).where(action_dispatches.c.action_id == action_id)
                ).first()
                consumed = conn.execute(
                    select(action_approvals.c.consumed_at).where(action_approvals.c.action_id == action_id)
                ).scalar_one_or_none()
                out.append((action, intent is not None, consumed is not None))
        return out
