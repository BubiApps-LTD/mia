# SPDX-License-Identifier: AGPL-3.0-only

"""Staleness, supersession and near-duplicate refusal of project memory notes (P18.09, ADR-0054).

- ``review_by`` defaults to ``verified_at`` + ``REVIEW_DAYS`` (hubs other than ``LONG_REVIEW_KINDS``, and
  topics) or + ``REVIEW_DAYS_LONG`` (``decisions``, ``glossary``, ``conventions``). ``MemoryService`` sets
  ``verified_at`` to today on a create, on a person's write and on an edit with ``verified=True``; any other
  write keeps the dates. A note is ``stale`` when today is past its ``review_by``; the system-kept runlog is
  never stale.
- On create, the word sets of title + summary (lowercased, split on anything that is not a letter or digit)
  are compared with every active note of the project by exact Jaccard; ``DUPLICATE_JACCARD`` or more is
  refused with ``memory_duplicate`` naming the note to update, unless ``distinct_from`` names it and the write
  has a reason.
- ``supersedes`` names an older note of the project; that note is flagged ``superseded by [[new]]``; nothing
  is deleted.

The thresholds are constants in ``mia.memory.budget`` beside the limits table.
"""

import re
from collections.abc import Collection, Iterable, Sequence
from datetime import date, timedelta
from typing import Final

from mia.memory.budget import DUPLICATE_JACCARD, LONG_REVIEW_KINDS, REVIEW_DAYS, REVIEW_DAYS_LONG
from mia.memory.store import MemoryStoreError, Note, NoteContent

__all__ = [
    "MemoryDuplicateError",
    "check_duplicate",
    "flags",
    "is_stale",
    "jaccard",
    "review_by",
    "superseded_by",
    "words",
]

_WORDS: Final = re.compile(r"[^\W_]+")


class MemoryDuplicateError(MemoryStoreError):
    """A new note's title and summary are a near-copy of an active note of the project."""

    code = "memory_duplicate"


def review_by(kind: str, verified_at: date) -> date:
    days = REVIEW_DAYS_LONG if kind in LONG_REVIEW_KINDS else REVIEW_DAYS
    return verified_at + timedelta(days=days)


def is_stale(note: Note | NoteContent, *, today: date) -> bool:
    """Today is past the note's ``review_by`` (from ``verified_at`` when unset); the runlog never is."""
    if note.kind == "runlog":
        return False
    if note.review_by is not None:
        due = date.fromisoformat(note.review_by)
    elif note.verified_at is not None:
        due = review_by(note.kind, date.fromisoformat(note.verified_at))
    else:
        return False
    return today > due


def superseded_by(notes: Iterable[Note]) -> dict[str, str]:
    """``{old slug: new slug}`` for every active note that supersedes another (the newest slug wins a tie)."""
    marks: dict[str, str] = {}
    for note in sorted(notes, key=lambda n: n.slug):
        if note.status == "active" and note.supersedes and note.supersedes != note.slug:
            marks[note.supersedes] = note.slug
    return marks


def flags(note: Note, notes: Sequence[Note], *, today: date) -> tuple[str, ...]:
    """The staleness and supersession flags of ``note`` (the index adds the review flags, P18.10)."""
    out: list[str] = []
    if is_stale(note, today=today):
        out.append("stale")
    newer = superseded_by(notes).get(note.slug)
    if newer is not None:
        out.append(f"superseded by [[{newer}]]")
    return tuple(out)


def words(text: str) -> frozenset[str]:
    """Lowercased words of ``text``: runs of letters and digits in any script."""
    return frozenset(_WORDS.findall(text.lower()))


def jaccard(a: frozenset[str], b: frozenset[str]) -> float:
    union = a | b
    return len(a & b) / len(union) if union else 0.0


def check_duplicate(
    notes: Sequence[Note],
    slug: str,
    content: NoteContent,
    *,
    distinct_from: Collection[str] = (),
    reason: str | None = None,
) -> None:
    """Refuse a new note whose title + summary words are a near-copy of an active note of the project.

    A match is let through only when ``distinct_from`` names it and ``reason`` says why the notes differ.
    """
    mine = words(f"{content.title} {content.summary}")
    scored = sorted(
        (
            (jaccard(mine, words(f"{n.title} {n.summary}")), n.slug)
            for n in notes
            if n.status == "active" and n.slug != slug
        ),
        key=lambda s: (-s[0], s[1]),
    )
    has_reason = bool((reason or "").strip())
    for score, other in scored:
        if score < DUPLICATE_JACCARD:
            return
        if other in distinct_from and has_reason:
            continue
        raise MemoryDuplicateError(
            f"memory_duplicate: looks like [[{other}]]; update it with memory_edit, or pass"
            f' distinct_from: ["{other}"] with a reason'
        )
