# SPDX-License-Identifier: AGPL-3.0-only

"""What a scheduled pull of a connection needs besides its credential (P11.14).

The app's scheduler (``mia.connectors.pulls``) calls a connector's
``pull_stream_to_lake(client, writer, stream, start, end, *, scope=...)`` when the method takes ``scope``:

- ``bindings``: the parts of the connection bound to projects, ``selector_type`` → sorted values (a
  RevenueCat project, a GA4 property…). A connector whose pull needs such a part reads it here; with none
  bound it raises ``NothingBound`` and the job stops with that reason (the user binds the part in the panel).
- ``scheduled_reports``: the definitions (JSON text) the agent put on the schedule for a GA4 property
  (``ga4_saved_reports``, P5.02); empty for every other source.

A connector also names the streams the daily gap scan checks (``gap_streams``: day streams whose pull covers
exactly the days of its window) and the lake accounts its pulls write (``lake_accounts(scope)``), so the gap
scan reads only this connection's days (U-09). A connector whose pulls read bound parts names their
``selector_type`` (``bound_selector``): its history backfill waits until a part is bound and runs again for
every part bound later, reading only the parts that miss the chunk's days.
"""

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field

from mia.connectors.base.errors import ConnectorError

__all__ = ["NOTHING_BOUND_TEXT", "NothingBound", "PullScope"]

NOTHING_BOUND_TEXT = "of this connection is bound to a project yet"
"""The words every ``NothingBound`` reason holds: a failed job whose stored error has them stopped only
because nothing was bound, so it is not counted as a failed feed (P11.51)."""


def _no_reports(_property_id: str) -> Sequence[str]:
    return ()


class NothingBound(ConnectorError):  # noqa: N818 - names the reason, like the shared error kinds
    """The pull needs a part of the connection bound to a project, and none is."""


@dataclass(frozen=True)
class PullScope:
    bindings: Mapping[str, tuple[str, ...]] = field(default_factory=dict)
    scheduled_reports: Callable[[str], Sequence[str]] = _no_reports

    def bound(self, selector_type: str) -> tuple[str, ...]:
        """The values of ``selector_type`` bound to a project (empty when none is)."""
        return tuple(self.bindings.get(selector_type, ()))

    def require(self, selector_type: str, what: str) -> tuple[str, ...]:
        """The bound values of ``selector_type``; ``NothingBound`` naming ``what`` when none is bound."""
        values = self.bound(selector_type)
        if not values:
            raise NothingBound(f"no {what} {NOTHING_BOUND_TEXT}: bind it on the connection's page")
        return values
