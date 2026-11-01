# SPDX-License-Identifier: AGPL-3.0-only

"""What a platform contributes to a proposal: one :class:`WriteSpec` per (platform, action type).

A spec is pure: from the action's params and the live entity it returns the planned :class:`Change` (the
live fields the action touches, their expected values after it, its inverse and platform warnings) or raises
:class:`ActionRejectedError` with the platform constraint it breaks. It never calls an API; the approval
engine reads the live state and dispatches. The connectors register their specs as their write tasks land
(Google Ads P9.06, Meta P9.07, Apple Ads P9.08, TikTok P9.09); until then ``WRITE_SPECS`` is empty and a
proposal for that platform is refused as not supported yet.
"""

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Final, Protocol

from mia.connectors.base.live import LiveEntity


class ActionRejectedError(ValueError):
    """The action breaks a platform constraint or its params are invalid; the message says which."""


@dataclass(frozen=True)
class Change:
    touched: tuple[str, ...]
    """The live fields the action changes or depends on; ``status`` is always re-read as well."""
    after: Mapping[str, Any]
    """The expected value of every changed field after the action."""
    inverse_action: str
    inverse_params: Mapping[str, Any]
    """The action (same catalog) that brings the touched fields back to their proposal-time values."""
    warnings: tuple[str, ...] = field(default_factory=tuple)


class WriteSpec(Protocol):
    source: str
    action_type: str

    def plan(self, kind: str, params: Mapping[str, Any], live: LiveEntity) -> Change:
        """The planned change of ``params`` on the live entity of ``kind``; ``ActionRejectedError``
        otherwise."""
        ...


WriteSpecs = Mapping[tuple[str, str], WriteSpec]
"""(source, action type) -> spec."""

WRITE_SPECS: Final[dict[tuple[str, str], WriteSpec]] = {}
"""The specs MIA ships; filled by the connector write tasks (P9.06-P9.09)."""
