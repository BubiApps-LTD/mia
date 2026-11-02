# SPDX-License-Identifier: AGPL-3.0-only

"""The action state machine (docs/writes/approval-engine.md#flow).

``pending_approval → approved → dispatching → applied | failed | partially_applied | unknown →
reconciled_* | stale | expired | rejected | cancelled | manual_required``. Every status change goes through
:func:`check` and is recorded in the append-only ``action_events`` log by ``mia.actions.store``; an action
in ``unknown`` (or ``dispatching``) blocks every new action on its entity until it is reconciled.
"""

from typing import Final

from mia.state.schema import ACTION_STATUSES

PENDING: Final = "pending_approval"

TRANSITIONS: Final[dict[str, frozenset[str]]] = {
    "pending_approval": frozenset({"approved", "rejected", "expired", "cancelled"}),
    "approved": frozenset({"dispatching", "stale", "failed", "manual_required"}),
    "dispatching": frozenset({"applied", "failed", "partially_applied", "unknown", "manual_required"}),
    "unknown": frozenset({"reconciled_applied", "reconciled_failed", "reconciled_partially_applied"}),
    "manual_required": frozenset({"applied", "failed", "cancelled", "expired"}),
}
"""status -> the statuses it may move to; a status without an entry is final."""

FINAL: Final = frozenset(s for s in ACTION_STATUSES if s not in TRANSITIONS)
OPEN: Final = frozenset(TRANSITIONS)
"""Statuses whose action is not finished."""
OUTCOME_UNKNOWN: Final = frozenset({"dispatching", "unknown"})
"""Statuses that block any new action on the same entity until the outcome is known."""


class TransitionError(ValueError):
    """A status change the state machine does not allow."""


def check(current: str, new: str) -> None:
    """Raise :class:`TransitionError` unless ``current → new`` is an allowed move."""
    if new not in ACTION_STATUSES:
        raise TransitionError(f"unknown status {new!r}")
    if new not in TRANSITIONS.get(current, frozenset()):
        raise TransitionError(f"an action in {current!r} cannot become {new!r}")
