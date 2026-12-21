# SPDX-License-Identifier: AGPL-3.0-only

"""Where an agent's memory write lands (P18.13, ADR-0052): at once, or held for the owner's review.

The three options of the owner decision P18.01 are all built; ``REVIEW_POLICY`` picks one. P19.04 set it to
the owner's answer (M40, 2026-12-21, ADR-0052 Accepted): option 1, ``confirmed_only``:

- ``confirmed_only`` (recommended): an agent write takes effect at once as a new revision, unless it touches
  a note a person confirmed (``confirmed_revision`` set) or a ``decisions`` or ``conventions`` note; those
  are held as proposals. Appending an entry to the runlog (``action == "log"``) is always direct, though an
  owner's runlog entry confirms the runlog; editing, archiving or reverting a confirmed runlog is held.
- ``every_write``: every agent write is held.
- ``none``: no agent write is held.

Whatever the option, ``memory_delete`` is always held, and the per-project setting **Review every agent
write** (P19.05) switches its project to ``every_write``. Writes by the owner, the system and imports run by
a person are never held: only ``author_kind == "agent"`` is routed. A held write still runs the whole
``MemoryService`` pipeline before its proposal is stored; agents never read a pending proposal.
"""

from collections.abc import Iterable
from typing import Final, Literal, Protocol

__all__ = ["HELD_KINDS", "POLICIES", "REVIEW_POLICY", "ReviewPolicy", "held"]

type ReviewPolicy = Literal["confirmed_only", "every_write", "none"]

POLICIES: Final[tuple[ReviewPolicy, ...]] = ("confirmed_only", "every_write", "none")
REVIEW_POLICY: ReviewPolicy = "confirmed_only"
"""The one routing constant: the owner's answer to P18.01 (M40 option 1, set by P19.04)."""
HELD_KINDS: Final = frozenset({"decisions", "conventions"})
"""Kinds whose every agent change waits for the owner under ``confirmed_only``."""


class _Confirmable(Protocol):
    @property
    def confirmed_revision(self) -> int | None: ...


def held(
    review: ReviewPolicy,
    *,
    action: str,
    author_kind: str,
    note: _Confirmable | None,
    kinds: Iterable[str],
    review_every_write: bool = False,
) -> bool:
    """Whether this write is stored as a proposal instead of a revision.

    ``note`` is the note as it is now (``None`` when the write creates it); ``kinds`` are its kind now and
    after the write; ``review_every_write`` is the project's setting."""
    if review not in POLICIES:
        raise ValueError(f"unknown review policy: {review}")
    if author_kind != "agent":
        return False
    if action == "delete":
        return True
    if review_every_write or review == "every_write":
        return True
    if review == "none":
        return False
    if action == "log" and all(kind == "runlog" for kind in kinds):
        return False  # appending to the runlog is direct even after an owner's entry confirmed it (P18.18)
    confirmed = note is not None and note.confirmed_revision is not None
    return confirmed or any(kind in HELD_KINDS for kind in kinds)
