# SPDX-License-Identifier: AGPL-3.0-only

"""What a platform contributes to a proposal: one :class:`WriteSpec` per (platform, action type).

A spec is pure: from the action's params and the live entity it returns the planned :class:`Change` (the
live fields the action touches, their expected values after it, its inverse and platform warnings) or raises
:class:`ActionRejectedError` with the platform constraint it breaks. It never calls an API; the approval
engine reads the live state and dispatches. The connectors register their specs as their write tasks land
(Google Ads P9.06, Meta P9.07, Apple Ads P9.08, TikTok P9.09); ``mia.actions.platforms`` collects them, and
a proposal for an action type without a spec is refused as not supported yet.
"""

from collections.abc import Collection, Mapping
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, Protocol, runtime_checkable

from mia.connectors.base.live import LiveEntity


class ActionRejectedError(ValueError):
    """The action breaks a platform constraint or its params are invalid; the message says which."""


@dataclass(frozen=True)
class Impact:
    """What the guardrails measure (docs/writes/guardrails.md), declared by the spec that knows the fields.

    Amounts are in the entity's ``currency`` and in whole currency units (not micros). A field left at its
    default means the action does not change that dimension.
    """

    currency: str | None = None
    budget_before: Decimal | None = None
    """The entity's daily budget before the action (``set_daily_budget``)."""
    budget_after: Decimal | None = None
    bid_before: Decimal | None = None
    """The bid or target value before the action (``set_bid_target``, keyword bids)."""
    bid_after: Decimal | None = None
    countries_added: int = 0
    keywords_added: int = 0
    starts_paused: bool = False
    """The action starts a paused entity."""
    started_budget: Decimal | None = None
    """The daily budget the started entity spends against; counted as a budget increase."""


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
    impact: Impact = field(default_factory=Impact)
    """What the guardrails measure; the default changes no budget, bid, country or keyword."""
    read_only: tuple[str, ...] = ()
    """Fields of ``touched`` the action only reads (never in ``after``) that a later version began to read:
    a proposal an older version recorded without them is still the same change at execution, and one that
    has them is still checked for staleness on them (a target CPA's account currency, P24 review r2)."""


class WriteSpec(Protocol):
    source: str
    action_type: str
    params: frozenset[str]
    """The top-level ``params`` keys the spec reads; a proposal with any other key is refused (P24.87)."""

    def plan(self, kind: str, params: Mapping[str, Any], live: LiveEntity) -> Change:
        """The planned change of ``params`` on the live entity of ``kind``; ``ActionRejectedError``
        otherwise."""
        ...


@runtime_checkable
class PartialInverse(Protocol):
    """A spec whose action changes several independent items at once (a bulk add): when only some of them
    applied, the inverse is narrowed to those, since the inverse of an item that was never created is
    refused."""

    def applied_inverse(self, inverse_params: Mapping[str, Any], applied: Collection[str]) -> dict[str, Any]:
        """``inverse_params`` for the changed fields in ``applied`` only (possibly with an empty list)."""
        ...


WriteSpecs = Mapping[tuple[str, str], WriteSpec]
"""(source, action type) -> spec."""
