# SPDX-License-Identifier: AGPL-3.0-only

"""Manual steps (P9.10, P17.25, docs/writes/approval-engine.md#manual-application-fallback).

A ``manual_required`` action is one the platform does not allow over its API: nothing was sent and its lock
is released. :class:`ManualSteps` holds the parts of that fallback that send nothing to the platform: the
direct link into the platform UI (:meth:`ManualSteps.link`), closing the step as ``cancelled``
(:meth:`ManualSteps.dismiss`) and the read-back verification (:meth:`ManualSteps.verify`, P17.26): it reads
the entity through the read-only live path and moves the step to ``applied`` only when every changed field
holds; otherwise the read-back is audited and the step stays open. A repeat on a step an earlier
verification already applied (the caller lost that answer) returns the same ``applied`` result and reads
or records nothing (:meth:`ManualSteps.verified`); so does a verification that overlaps the one that
applied it, whichever point it reached. Nothing is ever sent.

It imports neither ``mia.actions.approval`` nor ``mia.actions.executor``, so the panel (through
``ApprovalService``) and MCP (through ``ProposalService``, ``writes-mcp-no-approval``) run the same code.
"""

from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from datetime import datetime
from functools import partial
from typing import Any, Final

import anyio.to_thread
from sqlalchemy import Engine

from mia.actions.store import ActionRecord, ProposalStore, iso, plain
from mia.connectors.base.live import EntityNotFoundError, LiveEntity
from mia.state.db import immediate

MANUAL: Final = "manual_required"
APPLIED: Final = "applied"
MOVED: Final = "moved meanwhile"
MAX_DETAIL: Final = 500
GUARDRAIL_PREFIX: Final = "guardrail: "
"""How an audit detail of a guardrail refusal starts (P24.49): the engine writes it, the views classify it."""
ENGINE_ACTOR: Final = "system"
"""The audit actor of every event the engine writes itself (a guardrail refusal among them, P24.73)."""
GUARDRAIL_STATUS: Final = "failed"
"""The status a guardrail refusal moves the action to (P24.73): a ``rejected`` event is always a person's."""
READ_BACK_CHECK: Final = "read_back"
"""A kept read-back after a send, a reconciliation or a manual verification (the default ``check``)."""
STALENESS_CHECK: Final = "staleness"
"""A kept live read that found a touched field changed on the platform before anything was sent (P24.49)."""
APPLIED_FIELD: Final = "applied"
NOT_APPLIED_FIELD: Final = "not_applied"
NOT_CONFIRMED_FIELD: Final = "not_confirmed"
UNCHANGED_FIELD: Final = "unchanged"

ManualLink = Callable[[str, str, str, str], Awaitable[str | None]]
"""(connection_id, source, entity, campaign_id) → the entity's page in the platform UI (P9.10)."""
ReadBack = Callable[[str, str, str], Awaitable[LiveEntity]]
"""(connection_id, source, entity) → the entity's live state, read only (the proposals' live read)."""


@dataclass(frozen=True)
class Outcome:
    action_id: str
    status: str
    detail: str | None = None


def compare(expected: Mapping[str, Any], live: Mapping[str, Any]) -> tuple[list[str], list[str]]:
    """(matching, differing) fields of ``expected`` against the live values (both as plain JSON)."""
    fields = sorted(expected)
    now = plain({f: live.get(f) for f in fields})
    matching = [f for f in fields if now[f] == expected[f]]
    return matching, [f for f in fields if f not in matching]


def changed_held(action: ActionRecord, live: Mapping[str, Any]) -> tuple[list[str], list[str]]:
    """(changed fields that hold their proposed value, fields of ``after`` that differ from it).

    Only a field whose proposed value differs from its value before can count as applied: an unchanged
    field kept in ``after`` (a routing or strategy dependency such as the budget resource) holds whether
    or not anything was applied. It still counts against ``applied`` when its live value moved: the
    changed values were then read through another resource or strategy (a campaign moved to another
    budget of the same amount), so the read-back does not confirm them on the entity MIA wrote to."""
    matching, differing = compare(action.after, live)
    return [f for f in matching if action.before.get(f) != action.after[f]], differing


def kept_read_back(action: ActionRecord, live: LiveEntity) -> dict[str, Any]:
    """What the event of a read-back keeps (P24.28): the read time and, for every field of ``after``, the
    value sent, the source-reported live value and whether it holds (the same equality as :func:`compare`).
    Platform data as read; nothing is derived (U-01)."""
    fields = sorted(action.after)
    now = plain({f: live.fields.get(f) for f in fields})
    expected = plain(dict(action.after))
    return {
        "read_at": iso(live.read_at),
        "fields": [
            {"field": f, "expected": expected[f], "live": now[f], "held": now[f] == expected[f]}
            for f in fields
        ],
    }


def field_outcomes(action: ActionRecord, read_back: Mapping[str, Any]) -> dict[str, str]:
    """Per field of a kept read-back (:func:`kept_read_back`), the engine's verdict (P24.49).

    ``applied``: a changed field that holds its proposed value; ``unchanged``: a field kept in ``after``
    with the value it had before (a routing dependency) that still holds; ``not_applied``: a field whose
    live value is not the expected one; ``not_confirmed``: a changed field that holds while a dependency
    moved, so the value was read through another resource or strategy and is not confirmed on the entity
    MIA wrote to (the rule of :func:`changed_held`). Nothing was sent for a ``staleness`` read, so a field
    there is ``not_applied`` when it changed on the platform and ``unchanged`` when it still holds the
    value read at proposal time (P24.74). Equality verdicts on source values only (U-01)."""
    fields = [f for f in read_back.get("fields") or [] if isinstance(f, Mapping) and "field" in f]
    if read_back.get("check", READ_BACK_CHECK) != READ_BACK_CHECK:
        return {str(f["field"]): UNCHANGED_FIELD if f.get("held") else NOT_APPLIED_FIELD for f in fields}
    out: dict[str, str] = {}
    moved = False
    for f in fields:
        name = str(f["field"])
        changed = name not in action.after or action.before.get(name) != action.after[name]
        if not f.get("held"):
            out[name] = NOT_APPLIED_FIELD
            moved = moved or not changed
        else:
            out[name] = APPLIED_FIELD if changed else UNCHANGED_FIELD
    if moved:
        out = {k: NOT_CONFIRMED_FIELD if v == APPLIED_FIELD else v for k, v in out.items()}
    return out


def short(text: str) -> str:
    """An audit detail cut to :data:`MAX_DETAIL` characters."""
    return text if len(text) <= MAX_DETAIL else text[: MAX_DETAIL - 3] + "..."


def reason_detail(reason: str | None, default: str) -> str:
    """The audit detail of a closing: the given reason (stripped, cut) or ``default``."""
    return short(reason.strip()) if isinstance(reason, str) and reason.strip() else default


class ManualSteps:
    """The send-nothing part of the manual fallback over ``state.sqlite``; refusals raise ``error``."""

    def __init__(
        self,
        engine: Callable[[], Engine],
        clock: Callable[[], datetime],
        ui_link: ManualLink | None,
        error: type[ValueError],
    ) -> None:
        self._engine = engine
        self._clock = clock
        self._ui_link = ui_link
        self._error = error

    def _store(self) -> ProposalStore:
        return ProposalStore(self._engine())

    def open_step(self, action_id: str) -> ActionRecord:
        """The open manual step ``action_id`` (after expiring due steps); refused for any other status."""
        store = self._store()
        store.expire_due(self._clock())
        action = store.action(action_id)
        if action is None:
            raise self._error("unknown action")
        if action.status != MANUAL:
            raise self._error(f"the action is {action.status}; only a manual step can be verified or closed")
        return action

    def verified(self, action_id: str) -> Outcome | None:
        """The result of the verification that applied ``action_id``, if one did; else ``None``.

        ``applied`` is final and only :meth:`verify` moves a manual step there, so the action's
        ``manual_required → applied`` event is that result: a repeat returns it instead of a refusal."""
        store = self._store()
        action = store.action(action_id)
        if action is None or action.status != APPLIED:
            return None
        closing = [e for e in store.events([action_id]) if e.to_status == APPLIED]
        if not closing or closing[-1].from_status != MANUAL:
            return None
        return Outcome(action_id, APPLIED, closing[-1].detail)

    def _open_or_verified(self, action_id: str) -> ActionRecord | Outcome:
        """The open step ``action_id``, or the result of the verification that applied it. A verification
        that was still finishing when the first lookup ran may have applied it before the step is checked
        (an overlapping retry, P17 review round 1): the stored result is looked up again before a refusal."""
        done = self.verified(action_id)
        if done is not None:
            return done
        try:
            return self.open_step(action_id)
        except Exception:
            done = self.verified(action_id)
            if done is not None:
                return done
            raise

    async def link(self, action_id: str) -> str | None:
        """The direct link that opens a ``manual_required`` action's entity in the platform UI, if known."""
        action = await anyio.to_thread.run_sync(self._store().action, action_id)
        if action is None or action.status != MANUAL or self._ui_link is None:
            return None
        try:
            return await self._ui_link(action.connection_id, action.source, action.entity, action.campaign_id)
        except Exception:  # no credential any more or a malformed account: no link is shown
            return None

    async def verify(self, action_id: str, *, actor: str, read: ReadBack) -> Outcome:
        """Read back a change the user applied in the platform UI; ``applied`` when every field holds.

        Nothing is sent. A read-back that does not match yet (or fails) keeps the step open and is audited
        with ``actor``; a repeat on a step this verification already applied returns that result unchanged
        (nothing read, nothing recorded); any other step that is not open is refused."""
        step = await anyio.to_thread.run_sync(self._open_or_verified, action_id)
        if isinstance(step, Outcome):
            return step
        action = step
        try:
            live = await read(action.connection_id, action.source, action.entity)
        except EntityNotFoundError:
            note = "not verified: the entity is no longer in the account"
        except Exception as exc:
            note = f"not verified: the live read failed ({type(exc).__name__})"
        else:
            moved = (
                action.entity_kind != "campaign"
                and str(live.fields.get("campaign_id") or "") != action.campaign_id
            )
            matching, differing = changed_held(action, live.fields)
            when = iso(live.read_at)
            kept = kept_read_back(action, live)
            if moved:
                note = "not verified: the entity moved to another campaign"
            elif not differing:
                detail = (
                    f"applied manually in the platform UI; read-back at {when} matches every changed field"
                )
                return await anyio.to_thread.run_sync(
                    partial(self._settle, self.close, action_id, APPLIED, actor, detail, read_back=kept)
                )
            elif matching:
                note = (
                    f"not verified: read-back at {when} shows {', '.join(matching)} applied, "
                    f"{', '.join(differing)} not yet"
                )
            else:
                note = f"not verified: read-back at {when} shows no change yet ({', '.join(differing)})"
            return await anyio.to_thread.run_sync(
                partial(self._settle, self.note, action_id, actor, note, read_back=kept)
            )
        return await anyio.to_thread.run_sync(partial(self._settle, self.note, action_id, actor, note))

    def _settle(
        self,
        write: Callable[..., Outcome],
        action_id: str,
        *args: str,
        read_back: Mapping[str, Any] | None = None,
    ) -> Outcome:
        """Run a verification's closing or note; when another verification applied the step after this one
        found it open (an overlapping retry, P17 review round 2), return that stored result, the same one a
        later retry returns, instead of ``moved meanwhile``."""
        outcome = write(action_id, *args, read_back=read_back)
        if outcome.status != APPLIED or outcome.detail != MOVED:
            return outcome
        return self.verified(action_id) or outcome

    def dismiss(self, action_id: str, *, actor: str, detail: str) -> Outcome:
        """Close a manual step that will not be applied (``cancelled``); nothing was or will be sent."""
        self.open_step(action_id)
        return self.close(action_id, "cancelled", actor, detail)

    def close(
        self,
        action_id: str,
        new: str,
        actor: str,
        detail: str,
        *,
        read_back: Mapping[str, Any] | None = None,
    ) -> Outcome:
        """Move an open manual step to ``new``; ``moved meanwhile`` if it is no longer open.

        The read of the step and its move are one ``BEGIN IMMEDIATE`` transaction
        (``mia.state.db.immediate``): an overlapping closing waits for this one and then reads its result,
        never a stale snapshot that fails its write (P17 review r2, P17F-r1-P17-05)."""
        store = self._store()
        with immediate(self._engine()).begin() as conn:
            current = store.action(action_id, conn)
            if current is None or current.status != MANUAL:
                return Outcome(action_id, current.status if current else "unknown", MOVED)
            store.move(
                conn,
                action_id,
                new,
                actor=actor,
                now=self._clock(),
                detail=short(detail),
                read_back=read_back,
            )
        return Outcome(action_id, new, detail)

    def note(
        self, action_id: str, actor: str, detail: str, *, read_back: Mapping[str, Any] | None = None
    ) -> Outcome:
        """Audit a read-back that did not verify the step; the step stays open (one immediate transaction,
        as ``close``)."""
        store = self._store()
        with immediate(self._engine()).begin() as conn:
            current = store.action(action_id, conn)
            if current is None or current.status != MANUAL:
                return Outcome(action_id, current.status if current else "unknown", MOVED)
            store.note(
                conn, action_id, actor=actor, now=self._clock(), detail=short(detail), read_back=read_back
            )
        return Outcome(action_id, MANUAL, detail)
