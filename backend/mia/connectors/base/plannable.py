# SPDX-License-Identifier: AGPL-3.0-only

"""Streams that cannot have data are not scheduled (P11.52).

A connector may declare ``plannable(stream, connection) -> str | None``: the reason a declared stream of a
connection can never pull data (for example RevenueCat's ``transactions`` without an export bucket), or
``None`` when it is plannable. A connector without the hook plans every stream. The scheduler's ``plans()``
asks it once per stream and tick, and the panel shows the reason as "Not scheduled: <reason>".

The hook gets non-secret connection metadata only (``ConnectionFacts``), never the credential (U-08): the
names of the credential fields that hold a value, recorded when the credential is saved or used. A
connection saved before P11.52 has no such record until its next pull (``credential_fields is None``); the
hook then cannot tell and plans the stream. ``bound_selectors`` names the kinds of parts bound to a project
(P14.04: a store account's per-app streams wait for a bound app).
"""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

__all__ = ["ConnectionFacts", "bound_part_wait", "not_plannable"]


@dataclass(frozen=True)
class ConnectionFacts:
    """What a connector may read to decide whether a stream is plannable: never a credential value."""

    connection_id: str
    credential_fields: frozenset[str] | None = None
    """The names of the saved credential's fields that hold a value; ``None`` when not recorded yet."""
    bound_selectors: frozenset[str] | None = None
    """The ``selector_type``s of which at least one part of the connection is bound to a project (P14.04);
    ``None`` when the caller did not read the bindings."""

    def has(self, field: str) -> bool | None:
        """The saved credential fills ``field``; ``None`` when the field names are not known yet."""
        return None if self.credential_fields is None else field in self.credential_fields


def not_plannable(connector: Any, stream: str, connection: ConnectionFacts) -> str | None:
    """The connector's reason ``stream`` is not scheduled for ``connection``; ``None`` when it is."""
    hook: Callable[[str, ConnectionFacts], str | None] | None = getattr(connector, "plannable", None)
    if hook is None:
        return None
    reason = hook(stream, connection)
    return (reason.strip() or None) if isinstance(reason, str) else None


def bound_part_wait(
    streams: frozenset[str], selector: str, what: str, stream: str, connection: ConnectionFacts
) -> str | None:
    """The reason a per-part ``stream`` (one of ``streams``) is not scheduled while no ``selector`` part of
    the connection is bound (P14.04); ``None`` when one is, or when the bindings were not read."""
    if stream not in streams or connection.bound_selectors is None or selector in connection.bound_selectors:
        return None
    return f"reads only the {what}s bound to a project, and none is bound yet"
