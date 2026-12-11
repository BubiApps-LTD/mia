# SPDX-License-Identifier: AGPL-3.0-only

"""Manual steps (P9.10, P17.25, docs/writes/approval-engine.md#manual-application-fallback).

A ``manual_required`` action is one the platform does not allow over its API: nothing was sent and its lock
is released. :class:`ManualSteps` holds the parts of that fallback that send nothing to the platform: the
direct link into the platform UI (:meth:`ManualSteps.link`), closing the step as ``cancelled``
(:meth:`ManualSteps.dismiss`) and the audited status change or note a read-back verification writes.

It imports neither ``mia.actions.approval`` nor ``mia.actions.executor``, so the panel (through
``ApprovalService``) and MCP (through ``ProposalService``, ``writes-mcp-no-approval``) run the same code.
"""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Final

import anyio.to_thread
from sqlalchemy import Engine

from mia.actions.store import ActionRecord, ProposalStore

MANUAL: Final = "manual_required"
MAX_DETAIL: Final = 500

ManualLink = Callable[[str, str, str, str], Awaitable[str | None]]
"""(connection_id, source, entity, campaign_id) → the entity's page in the platform UI (P9.10)."""


@dataclass(frozen=True)
class Outcome:
    action_id: str
    status: str
    detail: str | None = None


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

    async def link(self, action_id: str) -> str | None:
        """The direct link that opens a ``manual_required`` action's entity in the platform UI, if known."""
        action = await anyio.to_thread.run_sync(self._store().action, action_id)
        if action is None or action.status != MANUAL or self._ui_link is None:
            return None
        try:
            return await self._ui_link(action.connection_id, action.source, action.entity, action.campaign_id)
        except Exception:  # no credential any more or a malformed account: no link is shown
            return None

    def dismiss(self, action_id: str, *, actor: str, detail: str) -> Outcome:
        """Close a manual step that will not be applied (``cancelled``); nothing was or will be sent."""
        self.open_step(action_id)
        return self.close(action_id, "cancelled", actor, detail)

    def close(self, action_id: str, new: str, actor: str, detail: str) -> Outcome:
        """Move an open manual step to ``new``; ``moved meanwhile`` if it is no longer open."""
        store = self._store()
        with self._engine().begin() as conn:
            current = store.action(action_id, conn)
            if current is None or current.status != MANUAL:
                return Outcome(action_id, current.status if current else "unknown", "moved meanwhile")
            store.move(conn, action_id, new, actor=actor, now=self._clock(), detail=short(detail))
        return Outcome(action_id, new, detail)

    def note(self, action_id: str, actor: str, detail: str) -> Outcome:
        """Audit a read-back that did not verify the step; the step stays open."""
        store = self._store()
        with self._engine().begin() as conn:
            current = store.action(action_id, conn)
            if current is None or current.status != MANUAL:
                return Outcome(action_id, current.status if current else "unknown", "moved meanwhile")
            store.note(conn, action_id, actor=actor, now=self._clock(), detail=short(detail))
        return Outcome(action_id, MANUAL, detail)
