# SPDX-License-Identifier: AGPL-3.0-only

"""Project memory budgets, refused at write time (P18.05, ADR-0054).

Every limit is a constant here, in UTF-8 bytes; tokens are reported as one per three bytes (the ``mcp:budget``
convention). ``MemoryService`` runs ``check_write`` and ``check_rate`` for every write by every author (agent,
owner, import, system) inside the write's transaction; a refusal is ``memory_budget`` and names the limit, the
would-be size and the way out (the largest sections of the note, or the notes to archive or merge). Nothing is
ever cut silently.

The index and the brief are bounded by construction: their limits are the sums of the maxima of their parts.
``docs/product/project-memory.md`` carries ``limits_table()`` verbatim (checked by ``memory:budget``).
"""

import re
from collections.abc import Sequence
from datetime import datetime, timedelta
from typing import Final

from mia.memory.store import MemoryStoreError, Note, NoteContent

__all__ = [
    "BRIEF_HEADER_BYTES",
    "BRIEF_RUNLOG_ENTRIES",
    "DUPLICATE_JACCARD",
    "INDEX_HEADER_BYTES",
    "LONG_REVIEW_KINDS",
    "MAX_ACTIVE_BODY_BYTES",
    "MAX_ACTIVE_NOTES",
    "MAX_AGENT_WRITES_PER_HOUR",
    "MAX_ANSWER_BYTES",
    "MAX_ARCHIVED_BYTES",
    "MAX_BRIEF_BYTES",
    "MAX_INDEX_BYTES",
    "MAX_INDEX_LINE_BYTES",
    "MAX_LINE_BYTES",
    "MAX_NOTE_BODY_BYTES",
    "MAX_OVERVIEW_BODY_BYTES",
    "MAX_RUNLOG_BODY_BYTES",
    "MAX_RUNLOG_ENTRIES",
    "MAX_RUNLOG_ENTRY_BYTES",
    "MAX_SLUG_BYTES",
    "MAX_SUMMARY_BYTES",
    "MAX_TITLE_BYTES",
    "MIN_SUMMARY_BYTES",
    "RATE_WINDOW",
    "REVIEW_DAYS",
    "REVIEW_DAYS_LONG",
    "REVISION_KEEP_DAYS",
    "REVISION_KEEP_NEWEST",
    "MemoryBudgetError",
    "body_limit",
    "check_rate",
    "check_write",
    "limit_rows",
    "limits_table",
    "paginate",
    "plain_limit_rows",
    "revisions_to_drop",
    "runlog_entries",
    "size",
    "tokens",
]

MAX_SLUG_BYTES: Final = 40
MAX_TITLE_BYTES: Final = 80
MIN_SUMMARY_BYTES: Final = 20
MAX_SUMMARY_BYTES: Final = 100
MAX_OVERVIEW_BODY_BYTES: Final = 2_000
MAX_RUNLOG_BODY_BYTES: Final = 6_000
MAX_RUNLOG_ENTRIES: Final = 20
MAX_RUNLOG_ENTRY_BYTES: Final = 300
MAX_NOTE_BODY_BYTES: Final = 4_000
MAX_LINE_BYTES: Final = 500
MAX_ACTIVE_NOTES: Final = 30
MAX_ACTIVE_BODY_BYTES: Final = 80_000
INDEX_HEADER_BYTES: Final = 200
MAX_INDEX_LINE_BYTES: Final = 180
MAX_INDEX_BYTES: Final = MAX_ACTIVE_NOTES * MAX_INDEX_LINE_BYTES + INDEX_HEADER_BYTES
BRIEF_HEADER_BYTES: Final = 200
BRIEF_RUNLOG_ENTRIES: Final = 3
MAX_BRIEF_BYTES: Final = (
    BRIEF_HEADER_BYTES
    + MAX_OVERVIEW_BODY_BYTES
    + MAX_ACTIVE_NOTES * MAX_INDEX_LINE_BYTES
    + BRIEF_RUNLOG_ENTRIES * MAX_RUNLOG_ENTRY_BYTES
)
MAX_ARCHIVED_BYTES: Final = 1_000_000
MAX_ANSWER_BYTES: Final = 12_000
REVISION_KEEP_DAYS: Final = 365
REVISION_KEEP_NEWEST: Final = 50
MAX_AGENT_WRITES_PER_HOUR: Final = 60
RATE_WINDOW: Final = timedelta(hours=1)
# Staleness and near-duplicates (P18.09, ``mia.memory.freshness``).
REVIEW_DAYS: Final = 90
REVIEW_DAYS_LONG: Final = 180
LONG_REVIEW_KINDS: Final = ("decisions", "glossary", "conventions")
DUPLICATE_JACCARD: Final = 0.6

_HEADING: Final = re.compile(r"^ {0,3}#{1,6}[ \t]+(.*?)[ \t#]*$")
_ENTRY: Final = re.compile(r"^- ")
_WAY_OUT_COUNT: Final = 5


class MemoryBudgetError(MemoryStoreError):
    """A write would break a memory limit; nothing was written."""

    code = "memory_budget"

    def __init__(self, message: str, *, limit: int, size: int) -> None:
        super().__init__(f"memory_budget: {message}")
        self.limit = limit
        self.size = size


def size(text: str) -> int:
    """UTF-8 bytes of ``text``."""
    return len(text.encode("utf-8"))


def tokens(n_bytes: int) -> int:
    """Reported tokens: one per three bytes, rounded."""
    return round(n_bytes / 3)


def body_limit(kind: str) -> int:
    if kind == "overview":
        return MAX_OVERVIEW_BODY_BYTES
    if kind == "runlog":
        return MAX_RUNLOG_BODY_BYTES
    return MAX_NOTE_BODY_BYTES


def runlog_entries(body: str) -> list[str]:
    """The runlog's entries: its list item lines (``- ...``), in order, without the newline."""
    return [line for line in body.split("\n") if _ENTRY.match(line)]


def _sections(body: str) -> list[tuple[str, int]]:
    """``(heading, bytes)`` per Markdown section; text before the first heading is its own section."""
    sections: list[tuple[str, int]] = []
    name, total = "(before the first heading)", 0
    for line in body.splitlines(keepends=True):
        heading = _HEADING.match(line.rstrip("\n"))
        if heading is not None:
            if total:
                sections.append((name, total))
            name, total = heading.group(1) or "(empty heading)", 0
        total += size(line)
    if total:
        sections.append((name, total))
    return sections


def _largest_sections(body: str) -> str:
    top = sorted(_sections(body), key=lambda s: -s[1])[:3]
    return ", ".join(f"{name!r} ({n:,} B)" for name, n in top)


def _oldest(notes: Sequence[Note]) -> str:
    """Slugs not changed for the longest time; the runlog is kept by the system and never suggested."""
    candidates = [n for n in notes if n.kind != "runlog"]
    oldest = sorted(candidates, key=lambda n: (n.updated_at, n.slug))[:_WAY_OUT_COUNT]
    return ", ".join(n.slug for n in oldest) or "none"


def _largest(notes: Sequence[Note]) -> str:
    top = sorted(notes, key=lambda n: (-size(n.body), n.slug))[:_WAY_OUT_COUNT]
    return ", ".join(f"{n.slug} ({size(n.body):,} B)" for n in top) or "none"


def _check_fields(slug: str, content: NoteContent) -> None:
    title = size(content.title)
    if not content.title.strip() or "\n" in content.title or "\r" in content.title:
        raise MemoryBudgetError(
            f"the title of {slug!r} must be one non-empty line", limit=MAX_TITLE_BYTES, size=title
        )
    if title > MAX_TITLE_BYTES:
        raise MemoryBudgetError(
            f"the title of {slug!r} would be {title:,} B; a title is at most {MAX_TITLE_BYTES:,} B:"
            " shorten it",
            limit=MAX_TITLE_BYTES,
            size=title,
        )
    summary = size(content.summary)
    if "\n" in content.summary or "\r" in content.summary:
        raise MemoryBudgetError(
            f"the summary of {slug!r} must be one line (it is the note's index line)",
            limit=MAX_SUMMARY_BYTES,
            size=summary,
        )
    if summary < MIN_SUMMARY_BYTES:
        raise MemoryBudgetError(
            f"the summary of {slug!r} would be {summary:,} B; a summary is one line of"
            f" {MIN_SUMMARY_BYTES:,} to {MAX_SUMMARY_BYTES:,} B: say what the note holds",
            limit=MIN_SUMMARY_BYTES,
            size=summary,
        )
    if summary > MAX_SUMMARY_BYTES:
        raise MemoryBudgetError(
            f"the summary of {slug!r} would be {summary:,} B; a summary is one line of"
            f" {MIN_SUMMARY_BYTES:,} to {MAX_SUMMARY_BYTES:,} B: shorten it",
            limit=MAX_SUMMARY_BYTES,
            size=summary,
        )


def _check_body(slug: str, content: NoteContent, status: str) -> None:
    body = size(content.body)
    # An archived runlog month page (``runlog-YYYY-MM``, P18.08) collects every entry rotated out in its
    # month: it has no entry count or body limit of its own, only the entry, line and project archive limits.
    month_page = content.kind == "runlog" and status == "archived"
    limit = MAX_ARCHIVED_BYTES if month_page else body_limit(content.kind)
    if body > limit:
        way_out = (
            "move older entries out of the runlog"
            if content.kind == "runlog"
            else "shorten it or split it into linked topic notes ([[slug]]); largest sections: "
            + _largest_sections(content.body)
        )
        raise MemoryBudgetError(
            f"the body of {slug!r} would be {body:,} B (~{tokens(body):,} tokens); the limit for a"
            f" {content.kind!r} note is {limit:,} B (~{tokens(limit):,} tokens): {way_out}",
            limit=limit,
            size=body,
        )
    if content.kind == "runlog":
        entries = runlog_entries(content.body)
        if len(entries) > MAX_RUNLOG_ENTRIES and not month_page:
            raise MemoryBudgetError(
                f"the runlog would hold {len(entries):,} entries; it keeps at most {MAX_RUNLOG_ENTRIES:,}"
                " entries: move the oldest ones out",
                limit=MAX_RUNLOG_ENTRIES,
                size=len(entries),
            )
        for number, entry in enumerate(entries, start=1):
            if size(entry) > MAX_RUNLOG_ENTRY_BYTES:
                raise MemoryBudgetError(
                    f"runlog entry {number} would be {size(entry):,} B; an entry is at most"
                    f" {MAX_RUNLOG_ENTRY_BYTES:,} B: a pointer, not a transcript; shorten it and link notes",
                    limit=MAX_RUNLOG_ENTRY_BYTES,
                    size=size(entry),
                )
    for number, line in enumerate(content.body.split("\n"), start=1):
        if size(line) > MAX_LINE_BYTES:
            raise MemoryBudgetError(
                f"line {number} of {slug!r} would be {size(line):,} B; a body line is at most"
                f" {MAX_LINE_BYTES:,} B: break it into a list or shorter paragraphs",
                limit=MAX_LINE_BYTES,
                size=size(line),
            )


def _check_project(notes: Sequence[Note], slug: str, content: NoteContent, status: str) -> None:
    others = [n for n in notes if n.slug != slug and n.status == status]
    body = size(content.body)
    if status == "active":
        count = len(others) + 1
        if count > MAX_ACTIVE_NOTES:
            raise MemoryBudgetError(
                f"the project would have {count:,} active notes; at most {MAX_ACTIVE_NOTES:,}: archive or"
                f" merge: {_oldest(others)} (not changed for the longest time)",
                limit=MAX_ACTIVE_NOTES,
                size=count,
            )
        total = sum(size(n.body) for n in others) + body
        if total > MAX_ACTIVE_BODY_BYTES:
            raise MemoryBudgetError(
                f"the project's active notes would hold {total:,} B (~{tokens(total):,} tokens); at most"
                f" {MAX_ACTIVE_BODY_BYTES:,} B: archive or merge: {_oldest(others)} (not changed for the"
                f" longest time); largest notes: {_largest(others)}",
                limit=MAX_ACTIVE_BODY_BYTES,
                size=total,
            )
        return
    total = sum(size(n.body) for n in others) + body
    if total > MAX_ARCHIVED_BYTES:
        raise MemoryBudgetError(
            f"the project's archived notes would hold {total:,} B; at most {MAX_ARCHIVED_BYTES:,} B:"
            f" delete an archived note first; largest archived notes: {_largest(others)}",
            limit=MAX_ARCHIVED_BYTES,
            size=total,
        )


def check_write(notes: Sequence[Note], slug: str, content: NoteContent, *, status: str, action: str) -> None:
    """Refuse a write that would break a limit.

    ``notes`` are every note of the project (archived included) as they are before the write; ``content`` and
    ``status`` are the note as it would be after it. Archiving checks only the archive cap, so archiving stays
    the way out of every other limit.
    """
    if action != "archive":
        _check_fields(slug, content)
        _check_body(slug, content, status)
    _check_project(notes, slug, content, status)


def check_rate(writes_in_window: int) -> None:
    """Refuse the agent write that would be the 61st of one token to one project within an hour."""
    count = writes_in_window + 1
    if count > MAX_AGENT_WRITES_PER_HOUR:
        raise MemoryBudgetError(
            f"this would be write {count:,} of this token to this project's memory within an hour; at most"
            f" {MAX_AGENT_WRITES_PER_HOUR:,} agent writes per token, project and hour: wait, and put what you"
            " learned into fewer, larger writes",
            limit=MAX_AGENT_WRITES_PER_HOUR,
            size=count,
        )


def paginate(items: Sequence[str], limit: int = MAX_ANSWER_BYTES) -> list[list[str]]:
    """Split a read answer into pages of at most ``limit`` bytes, keeping the items' order and whole items."""
    pages: list[list[str]] = []
    page: list[str] = []
    used = 0
    for item in items:
        n = size(item)
        if n > limit:
            raise MemoryBudgetError(
                f"one item of the answer is {n:,} B; a page is at most {limit:,} B", limit=limit, size=n
            )
        if page and used + n > limit:
            pages.append(page)
            page, used = [], 0
        page.append(item)
        used += n
    if page:
        pages.append(page)
    return pages


def revisions_to_drop(revisions: Sequence[tuple[int, datetime]], *, now: datetime) -> list[int]:
    """Revisions of one note the nightly maintenance may drop.

    Kept: the newest 50 and every revision of the last 365 days; the rest is dropped, oldest first.
    """
    newest_first = sorted(revisions, key=lambda r: -r[0])
    cutoff = now - timedelta(days=REVISION_KEEP_DAYS)
    return sorted(rev for rev, created in newest_first[REVISION_KEEP_NEWEST:] if created < cutoff)


def limit_rows() -> list[tuple[str, str]]:
    """The limits as ``(limit, value)`` rows in Markdown, generated from the constants."""
    index_lines = MAX_ACTIVE_NOTES * MAX_INDEX_LINE_BYTES
    runlog_part = BRIEF_RUNLOG_ENTRIES * MAX_RUNLOG_ENTRY_BYTES
    rows = [
        ("`slug` / `title`", f"≤ {MAX_SLUG_BYTES:,} B / ≤ {MAX_TITLE_BYTES:,} B"),
        ("`summary`", f"one line, {MIN_SUMMARY_BYTES:,}\u2013{MAX_SUMMARY_BYTES:,} B"),
        ("`overview` body", f"≤ {MAX_OVERVIEW_BODY_BYTES:,} B (~{tokens(MAX_OVERVIEW_BODY_BYTES):,} tokens)"),
        (
            "`runlog` body",
            f"≤ {MAX_RUNLOG_BODY_BYTES:,} B and ≤ {MAX_RUNLOG_ENTRIES:,} entries; entry ≤"
            f" {MAX_RUNLOG_ENTRY_BYTES:,} B",
        ),
        ("any other note body", f"≤ {MAX_NOTE_BODY_BYTES:,} B (~{tokens(MAX_NOTE_BODY_BYTES):,} tokens)"),
        ("line in a body", f"≤ {MAX_LINE_BYTES:,} B"),
        ("active notes per project (hubs, topics and the runlog)", f"≤ {MAX_ACTIVE_NOTES:,}"),
        (
            "active body bytes per project",
            f"≤ {MAX_ACTIVE_BODY_BYTES:,} B (~{tokens(MAX_ACTIVE_BODY_BYTES):,} tokens)",
        ),
        (
            "generated index",
            f"≤ {MAX_ACTIVE_NOTES:,} lines \u00d7 ≤ {MAX_INDEX_LINE_BYTES:,} B"
            f" + {INDEX_HEADER_BYTES:,} B header = ≤ {MAX_INDEX_BYTES:,} B",
        ),
        (
            f"brief = header + overview + index + last {BRIEF_RUNLOG_ENTRIES} runlog entries",
            f"≤ {BRIEF_HEADER_BYTES:,} + {MAX_OVERVIEW_BODY_BYTES:,} + {index_lines:,} + {runlog_part:,} ="
            f" **≤ {MAX_BRIEF_BYTES:,} B (~{tokens(MAX_BRIEF_BYTES):,} tokens)**",
        ),
        ("archived bytes per project (archived notes + runlog months)", f"≤ {MAX_ARCHIVED_BYTES:,} B"),
        (
            "answers of `memory_read`, `memory_search`, `memory_history`, `memory_export`",
            f"≤ {MAX_ANSWER_BYTES:,} B per call, paged",
        ),
        (
            "revisions",
            f"every revision of the last {REVISION_KEEP_DAYS:,} days and the newest"
            f" {REVISION_KEEP_NEWEST:,} per note are kept",
        ),
        ("agent writes per token and project", f"≤ {MAX_AGENT_WRITES_PER_HOUR:,} per hour"),
        (
            "review by (stale after)",
            f"`verified_at` + {REVIEW_DAYS} days; + {REVIEW_DAYS_LONG} days for"
            f" {', '.join(f'`{k}`' for k in LONG_REVIEW_KINDS)}; the runlog is never stale",
        ),
        (
            "near-duplicate on create (title + summary words, Jaccard)",
            f"≥ {DUPLICATE_JACCARD} refused unless `distinct_from` names the note, with a reason",
        ),
    ]
    return rows


def plain_limit_rows() -> list[tuple[str, str]]:
    """``limit_rows`` without Markdown marks: what the panel's Memory settings card and
    ``memory_settings_get`` show (P19.05)."""
    return [(name.replace("`", ""), value.replace("`", "").replace("**", "")) for name, value in limit_rows()]


def limits_table() -> str:
    """The limits table of ``docs/product/project-memory.md``, generated from the constants."""
    rows = limit_rows()
    lines = ["| Limit | Value |", "|---|---|", *(f"| {name} | {value} |" for name, value in rows)]
    return "\n".join(lines) + "\n"
