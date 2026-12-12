# SPDX-License-Identifier: AGPL-3.0-only

"""Note kinds, slugs, links and templates of project memory (P18.04, ADR-0050).

- Eight hubs exist at most once per project and their slug equals their kind; ``topic`` notes are free, one
  subject per note; ``runlog`` is kept by the system (the active ``runlog`` and archived ``runlog-YYYY-MM``).
  ``index`` and ``rules`` are generated or packaged pages, never stored, so no note may take those names.
- A topic slug is kebab-case ASCII (``[a-z0-9]+(-[a-z0-9]+)*``), at most 40 bytes, and not a reserved name.
- ``[[slug]]`` and ``[[slug#heading]]`` are parsed on write; a link to a missing or archived note is refused
  with the nearest slugs of the same project as hints. Backlinks are computed on read, never stored.
- Bodies are Markdown without raw HTML; Markdown links go only to ``http(s)``. Code spans and fenced code are
  literal text and are not checked for links or HTML.

``check_note`` is the first check of the one write pipeline, ``MemoryService`` (P18.05).
"""

import difflib
import re
from collections.abc import Collection, Iterable, Sequence
from dataclasses import replace
from typing import Final

from mia.memory.budget import MAX_SLUG_BYTES
from mia.memory.store import MemoryExistsError, MemoryNotFoundError, MemoryStoreError, Note, NoteContent

__all__ = [
    "GENERATED_PAGES",
    "HUB_KINDS",
    "KINDS",
    "MAX_SLUG_BYTES",
    "TEMPLATES",
    "MemoryKindError",
    "MemoryLinkError",
    "MemoryMarkdownError",
    "backlinks",
    "check_entry",
    "check_note",
    "link_targets",
    "parse_links",
]

HUB_KINDS: Final = (
    "overview",
    "product",
    "ads",
    "revenue",
    "data-notes",
    "decisions",
    "glossary",
    "conventions",
)
KINDS: Final = (*HUB_KINDS, "topic", "runlog")
GENERATED_PAGES: Final = ("index", "rules")

_HEADINGS: Final[dict[str, tuple[str, ...]]] = {
    "overview": ("Overview", "What the app is for", "Audience", "Business model", "Positioning"),
    "product": ("Product", "Features", "Releases", "Paywall and onboarding", "Repo pointers"),
    "ads": ("Ads", "Networks", "Campaign structure and naming", "What was tried and why"),
    "revenue": ("Revenue", "Monetisation model", "Products and prices", "Revenue source of truth"),
    "data-notes": ("Data notes", "Missing sources", "Known gaps", "Event meanings", "Tracking changes"),
    "decisions": ("Decisions", "YYYY-MM-DD: decision"),
    "glossary": ("Glossary", "Terms", "Campaign codes", "Event names"),
    "conventions": ("Conventions", "Rules for agents on this project"),
    "topic": ("Topic", "Facts", "Sources"),
    "runlog": ("Runlog",),
}
TEMPLATES: Final[dict[str, str]] = {
    kind: "\n".join([f"# {title}", *(f"\n## {h}" for h in rest)]) + "\n"
    for kind, (title, *rest) in _HEADINGS.items()
}

_TOPIC_SLUG: Final = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
_RUNLOG_MONTH: Final = re.compile(r"runlog-\d{4}-(?:0[1-9]|1[0-2])")
_FENCE: Final = re.compile(r"^ {0,3}(`{3,}|~{3,}).*?(?:^ {0,3}\1[`~]*[ \t]*$|\Z)", re.MULTILINE | re.DOTALL)
_CODE_SPAN: Final = re.compile(r"(`+)(?!`).+?(?<!`)\1(?!`)", re.DOTALL)
_WIKILINK: Final = re.compile(r"\[\[([^\[\]|#\n]*)(?:#([^\[\]|\n]*))?(?:\|[^\[\]\n]*)?\]\]")
_HTML: Final = re.compile(r"<(?:[A-Za-z][A-Za-z0-9-]*(?:\s|/?>)|/[A-Za-z]|!--|!\[CDATA\[|![A-Za-z]|\?)")
_AUTOLINK: Final = re.compile(r"<([A-Za-z][A-Za-z0-9+.-]{1,31}:[^\s<>]*|[^\s<>@]+@[^\s<>]+)>")
_INLINE_LINK: Final = re.compile(r"\]\(\s*<?([^\s)>]*)")
_REFERENCE: Final = re.compile(r"^ {0,3}\[[^\]\n]+\]:[ \t]*<?([^\s>]+)", re.MULTILINE)
_HTTP: Final = re.compile(r"https?://\S", re.IGNORECASE)


class MemoryKindError(MemoryStoreError):
    """Unknown kind, invalid slug or a second hub."""

    code = "memory_kind"


class MemoryLinkError(MemoryStoreError):
    """A ``[[link]]`` to a note that is missing or archived in this project."""

    code = "memory_link"


class MemoryMarkdownError(MemoryStoreError):
    """Raw HTML or a Markdown link that does not go to http(s)."""

    code = "memory_markdown"


def _prose(body: str) -> str:
    """The body without fenced code and code spans: the text Markdown renders as Markdown."""
    body = _FENCE.sub(lambda m: "\n" * m.group(0).count("\n"), body)
    return _CODE_SPAN.sub(" ", body)


def parse_links(body: str) -> tuple[tuple[str, str | None], ...]:
    """Every ``[[slug]]`` / ``[[slug#heading]]`` outside code, in order of appearance."""
    return tuple(
        (m.group(1).strip(), (m.group(2) or "").strip() or None) for m in _WIKILINK.finditer(_prose(body))
    )


def backlinks(notes: Iterable[Note], slug: str) -> tuple[str, ...]:
    """Slugs of the active notes that link to ``slug``, sorted; computed on read, never stored."""
    return tuple(sorted(n.slug for n in notes if n.status == "active" and n.slug != slug and slug in n.links))


def _check_slug(slug: str, kind: str) -> None:
    if kind not in KINDS:
        raise MemoryKindError(f"memory_kind: unknown kind {kind!r}; one of {', '.join(KINDS)}")
    if kind in HUB_KINDS:
        if slug != kind:
            raise MemoryKindError(
                f"memory_kind: the slug of the {kind!r} hub is {kind!r}, not {slug!r}; write a topic note"
                " for another subject"
            )
        return
    if kind == "runlog":
        if slug != "runlog" and not _RUNLOG_MONTH.fullmatch(slug):
            raise MemoryKindError(f"memory_kind: a runlog slug is 'runlog' or 'runlog-YYYY-MM', not {slug!r}")
        return
    if len(slug.encode("utf-8")) > MAX_SLUG_BYTES or not _TOPIC_SLUG.fullmatch(slug):
        raise MemoryKindError(
            f"memory_kind: invalid slug {slug!r}: use lowercase ASCII letters and digits joined by single"
            f" hyphens (kebab-case), at most {MAX_SLUG_BYTES} bytes, e.g. 'aso-keywords'"
        )
    if slug in KINDS or slug in GENERATED_PAGES or slug.startswith("runlog-"):
        raise MemoryKindError(
            f"memory_kind: {slug!r} is reserved (a kind name, a generated page or a runlog month);"
            " write to that hub or pick another topic slug"
        )


def _check_markdown(body: str) -> None:
    prose = _prose(body)
    for autolink in _AUTOLINK.finditer(prose):
        if not _HTTP.match(autolink.group(1)):
            raise MemoryMarkdownError(
                f"memory_markdown: link <{autolink.group(1)[:60]}> does not go to http(s); only http and"
                " https links are allowed, link notes with [[slug]]"
            )
    without_autolinks = _AUTOLINK.sub(" ", prose)
    html = _HTML.search(without_autolinks)
    if html is not None:
        start = html.start()
        raise MemoryMarkdownError(
            f"memory_markdown: raw HTML is not allowed ({without_autolinks[start : start + 30]!r}); write"
            " plain Markdown"
        )
    for match in (*_INLINE_LINK.finditer(prose), *_REFERENCE.finditer(prose)):
        target = match.group(1)
        if not _HTTP.match(target):
            raise MemoryMarkdownError(
                f"memory_markdown: link target {target[:60]!r} does not go to http(s); only http and https"
                " links are allowed, link notes with [[slug]]"
            )


def _check_links(
    notes: Sequence[Note], slug: str, body: str, coming: Collection[str] = ()
) -> tuple[str, ...]:
    by_slug = {n.slug: n for n in notes}
    active = sorted(n.slug for n in notes if n.status == "active" and n.slug != slug)
    targets: list[str] = []
    for target, _heading in parse_links(body):
        note = by_slug.get(target)
        if (
            target == slug
            or target in GENERATED_PAGES
            or (note is not None and note.status == "active")
            or (note is None and target in coming)
        ):
            if target not in targets:
                targets.append(target)
            continue
        near = difflib.get_close_matches(target, active, n=3, cutoff=0.6)
        hint = (
            "did you mean " + ", ".join(f"[[{s}]]" for s in near)
            if near
            else "no close note; existing: " + (", ".join(f"[[{s}]]" for s in active[:10]) or "none")
        )
        state = "is archived; restore it or link an active note" if note is not None else "names no note"
        raise MemoryLinkError(f"memory_link: [[{target}]] {state} in this project; {hint}")
    return tuple(targets)


def check_note(
    notes: Sequence[Note], slug: str, content: NoteContent, *, creating: bool, coming: Collection[str] = ()
) -> NoteContent:
    """Check kind, slug, hub uniqueness, Markdown and links of a write; return the content with its links.

    ``notes`` are every note of the project, archived ones included (``MemoryStore.list(project,
    include_archived=True)``); hints and link targets come only from them (U-09). ``coming`` are slugs an
    import creates in the same transaction (notes that link each other, P19 review r1): a link to one of
    them passes here and the import checks after the set that each one exists.
    """
    _check_slug(slug, content.kind)
    existing = next((n for n in notes if n.slug == slug), None)
    if creating and existing is not None:
        if content.kind in HUB_KINDS:
            raise MemoryKindError(
                f"memory_kind: this project already has the {content.kind!r} hub"
                f"{' (archived; restore it)' if existing.status != 'active' else ''}; edit it instead"
            )
        raise MemoryExistsError(f"memory_exists: note {slug!r} already exists; edit it instead")
    if not creating:
        if existing is None:
            raise MemoryNotFoundError(f"memory_not_found: no note {slug!r} in this project")
        if existing.kind != content.kind:
            raise MemoryKindError(
                f"memory_kind: note {slug!r} is of kind {existing.kind!r}; a note's kind does not change"
            )
    _check_markdown(content.body)
    _check_supersedes(notes, slug, content.supersedes)
    return replace(content, links=_check_links(notes, slug, content.body, coming))


def _check_supersedes(notes: Sequence[Note], slug: str, supersedes: str | None) -> None:
    """``supersedes`` names another note of this project, active or archived (P18.09); nothing is deleted."""
    if supersedes is None:
        return
    if supersedes == slug:
        raise MemoryLinkError(f"memory_link: note {slug!r} cannot supersede itself")
    if not any(n.slug == supersedes for n in notes):
        raise MemoryLinkError(
            f"memory_link: supersedes [[{supersedes}]] names no note in this project; name the older note"
            " this one replaces"
        )


def check_entry(notes: Sequence[Note], entry: str) -> tuple[str, ...]:
    """Check the Markdown and links of one new runlog entry (P18.08); return its link targets.

    Only the new entry is checked: older entries were checked when they were written, and a note they link
    may since have been archived.
    """
    _check_markdown(entry)
    return _check_links(notes, "runlog", entry)


def link_targets(body: str) -> tuple[str, ...]:
    """The distinct ``[[slug]]`` targets of ``body`` in order, unchecked (text moved by the system)."""
    return tuple(dict.fromkeys(target for target, _heading in parse_links(body) if target))
