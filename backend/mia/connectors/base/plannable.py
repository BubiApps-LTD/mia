# SPDX-License-Identifier: AGPL-3.0-only

"""Streams that cannot have data are not scheduled (P11.52).

A connector may declare ``plannable(stream, connection) -> str | None``: the reason a declared stream of a
connection can never pull data (for example RevenueCat's ``transactions`` without an export bucket), or
``None`` when it is plannable. A connector without the hook plans every stream. The scheduler's ``plans()``
asks it once per stream and tick, and the panel shows the reason as "Not scheduled: <reason>".

The hook gets non-secret connection metadata only (``ConnectionFacts``), never the credential (U-08): the
names of the credential fields that hold a value, recorded when the credential is saved or used. A
connection saved before P11.52 has no such record until its next pull (``credential_fields is None``); the
hook then cannot tell and plans the stream.
"""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

__all__ = ["ConnectionFacts", "not_plannable"]


@dataclass(frozen=True)
class ConnectionFacts:
    """What a connector may read to decide whether a stream is plannable: never a credential value."""

    connection_id: str
    credential_fields: frozenset[str] | None = None
    """The names of the saved credential's fields that hold a value; ``None`` when not recorded yet."""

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
