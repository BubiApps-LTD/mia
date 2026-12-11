# SPDX-License-Identifier: AGPL-3.0-only

"""``MemoryService``: the one write pipeline of project memory (P18.05, ADR-0054).

Every author writes through it: the MCP tools (agents), the panel API (the owner), import and the system. Each
write runs, in order and inside the write's own ``BEGIN IMMEDIATE`` transaction (the store's ``guard``):

1. kind, slug, Markdown and link checks (``mia.memory.kinds.check_note``, P18.04);
2. budget checks (``mia.memory.budget.check_write``) on the note as it would be after the write, against every
   note of the project as it is before it;
3. for an agent, the write rate per token, project and hour (``mia.memory.budget.check_rate``), counting
   revisions and held writes;
4. content screening (``mia.memory.screen``, P18.06) of the title, summary and body as they would be after the
   write: every vault value (each record is opened before the transaction starts), the values the process
   redactor knows, credential shapes, personal data, instruction-like and hidden text; archive only (the text
   does not change) skips it;
5. on create, the near-duplicate check (``mia.memory.freshness.check_duplicate``, P18.09);
6. the checks later tasks plug in here (figures P18.07).

Verification dates (P18.09): a create, a person's (owner's) write and an update with ``verified=True`` set
``verified_at`` to today and ``review_by`` to its default (``mia.memory.freshness.review_by``); an import
keeps the dates it carries; any other write keeps the note's dates, so an agent cannot set or move them
silently.

A refused write raises the check's error and changes nothing. Every write names one project (U-09).

Runlog (P18.08): ``log`` appends one ``- YYYY-MM-DD <client>: text [[refs]]`` entry to the ``runlog`` note as
a revision by its author. When the runlog would pass 20 entries or 6,000 B, its oldest entries move to the
archived ``runlog-YYYY-MM`` page of their month as system revisions, in the same transaction. Whenever a write
would leave the project's archived notes over 1,000,000 B, the oldest archived runlog month is dropped first:
a system revision (action ``delete``) empties its body; when no month is left the write is refused with
"delete an archived note".
"""

import json
import re
from collections import defaultdict
from collections.abc import Collection, Sequence
from dataclasses import replace
from datetime import UTC, date, datetime
from typing import Any, Final

from sqlalchemy import Connection, Engine, func, select, union_all

from mia.memory import budget
from mia.memory.freshness import check_duplicate, review_by
from mia.memory.kinds import TEMPLATES, check_entry, check_note, link_targets
from mia.memory.screen import screen, vault_matcher
from mia.memory.store import (
    MAX_CLIENT_NAME_BYTES,
    Guard,
    MemoryStateError,
    MemoryStore,
    Note,
    NoteContent,
    WriteMeta,
)
from mia.state.schema import memory_proposals, memory_revisions
from mia.vault import REDACTOR, Redactor, Vault

__all__ = ["RUNLOG_SLUG", "MemoryService"]

RUNLOG_SLUG: Final = "runlog"
_ENTRY_DATE: Final = re.compile(r"^- (\d{4}-(?:0[1-9]|1[0-2]))-\d{2} ")
_ROTATION: Final = WriteMeta(author_kind="system", reason="runlog rotation", sources=("runlog",))
_ARCHIVE_CAP: Final = WriteMeta(
    author_kind="system", reason="archive cap: oldest runlog month dropped", sources=("runlog",)
)


def _content(values: dict[str, Any]) -> NoteContent:
    links = values["links"]
    return NoteContent(
        kind=values["kind"],
        title=values["title"],
        summary=values["summary"],
        body=values["body"],
        verified_at=values["verified_at"],
        review_by=values["review_by"],
        as_of=values["as_of"],
        supersedes=values["supersedes"],
        links=tuple(json.loads(links) if isinstance(links, str) else links),
    )


def _note_content(note: Note) -> NoteContent:
    return NoteContent(
        kind=note.kind,
        title=note.title,
        summary=note.summary,
        body=note.body,
        verified_at=note.verified_at,
        review_by=note.review_by,
        as_of=note.as_of,
        supersedes=note.supersedes,
        links=note.links,
    )


def _dated(
    content: NoteContent, meta: WriteMeta, existing: Note | None, now: datetime, *, verified: bool
) -> NoteContent:
    """``content`` with the verification dates this write may set (P18.09)."""
    today = now.date()
    if meta.author_kind == "import" and content.verified_at is not None:
        due = (
            content.review_by or review_by(content.kind, date.fromisoformat(content.verified_at)).isoformat()
        )
        return replace(content, review_by=due)
    if existing is None or verified or meta.author_kind in ("owner", "import"):
        return replace(
            content, verified_at=today.isoformat(), review_by=review_by(content.kind, today).isoformat()
        )
    return replace(content, verified_at=existing.verified_at, review_by=existing.review_by)


def _body(lines: Sequence[str]) -> str:
    return "\n".join(lines).rstrip("\n") + "\n"


def _make_archive_room(
    conn: Connection, store: MemoryStore, project_id: str, slug: str, body: int, now: datetime
) -> None:
    """Drop the oldest archived runlog months while the project's archived bytes, with ``slug`` holding a body
    of ``body`` bytes, would pass the cap; each drop is a system revision that empties the month's body. When
    no month is left, ``budget.check_write`` refuses the write (and the transaction rolls the drops back)."""
    while True:
        notes = MemoryStore.notes_in(conn, project_id)
        others = [n for n in notes if n.status == "archived" and n.slug != slug]
        if sum(budget.size(n.body) for n in others) + body <= budget.MAX_ARCHIVED_BYTES:
            return
        months = sorted((n for n in others if n.kind == "runlog" and n.body), key=lambda n: n.slug)
        if not months:
            return
        oldest = months[0]
        store.write_in(
            conn, oldest, "delete", replace(_note_content(oldest), body="", links=()), _ARCHIVE_CAP, now=now
        )


def _agent_writes(conn: Connection, project_id: str, actor: str | None, now: datetime) -> int:
    """Agent writes (revisions and held writes) of ``actor`` to the project in the hour before ``now``."""
    since = (now - budget.RATE_WINDOW).isoformat()
    parts = []
    for table in (memory_revisions, memory_proposals):
        actor_match = table.c.actor.is_(None) if actor is None else table.c.actor == actor
        parts.append(
            select(table.c.created_at).where(
                table.c.project_id == project_id,
                table.c.author_kind == "agent",
                actor_match,
                table.c.created_at > since,
            )
        )
    writes = union_all(*parts).subquery()
    return int(conn.execute(select(func.count()).select_from(writes)).scalar_one())


class MemoryService:
    """The write pipeline. ``vault`` is the app's vault: every write screens against all of its records, so a
    production service always gets one (without it only the process redactor's values are matched).
    ``allowed_addresses`` are the support e-mail addresses the owner allow-lists (P19.05)."""

    def __init__(
        self, engine: Engine, *, vault: Vault | None = None, allowed_addresses: Collection[str] = ()
    ) -> None:
        self.store = MemoryStore(engine)
        self.vault = vault
        self.allowed_addresses = tuple(allowed_addresses)

    def _matchers(self) -> tuple[Redactor, ...]:
        return (REDACTOR,) if self.vault is None else (REDACTOR, vault_matcher(self.vault))

    def create(
        self,
        project_id: str,
        slug: str,
        content: NoteContent,
        meta: WriteMeta,
        *,
        now: datetime,
        distinct_from: Collection[str] = (),
    ) -> Note:
        """Create a note; ``distinct_from`` lets near-duplicates of the named notes through, with a reason."""
        now = now.astimezone(UTC)
        content = _dated(content, meta, None, now, verified=False)
        checked = check_note(self.store.list(project_id, include_archived=True), slug, content, creating=True)
        guard = self._guard(project_id, slug, "create", meta, now, distinct_from=tuple(distinct_from))
        return self.store.create(project_id, slug, checked, meta, now=now, guard=guard)

    def update(
        self,
        project_id: str,
        slug: str,
        content: NoteContent,
        *,
        base_revision: int,
        meta: WriteMeta,
        now: datetime,
        verified: bool = False,
    ) -> Note:
        """Replace a note's content. ``verified`` (``memory_edit``'s ``verified: true``) moves ``verified_at``
        to today."""
        now = now.astimezone(UTC)
        notes = self.store.list(project_id, include_archived=True)
        existing = next((n for n in notes if n.slug == slug), None)
        content = _dated(content, meta, existing, now, verified=verified)
        checked = check_note(notes, slug, content, creating=False)
        guard = self._guard(project_id, slug, "update", meta, now)
        return self.store.update(
            project_id, slug, checked, base_revision=base_revision, meta=meta, now=now, guard=guard
        )

    def archive(
        self, project_id: str, slug: str, *, base_revision: int, meta: WriteMeta, now: datetime
    ) -> Note:
        now = now.astimezone(UTC)
        guard = self._guard(project_id, slug, "archive", meta, now)
        return self.store.archive(
            project_id, slug, base_revision=base_revision, meta=meta, now=now, guard=guard
        )

    def restore(
        self, project_id: str, slug: str, *, base_revision: int, meta: WriteMeta, now: datetime
    ) -> Note:
        now = now.astimezone(UTC)
        guard = self._guard(project_id, slug, "restore", meta, now)
        return self.store.restore(
            project_id, slug, base_revision=base_revision, meta=meta, now=now, guard=guard
        )

    def revert(
        self,
        project_id: str,
        slug: str,
        *,
        to_revision: int,
        base_revision: int,
        meta: WriteMeta,
        now: datetime,
    ) -> Note:
        now = now.astimezone(UTC)
        guard = self._guard(project_id, slug, "revert", meta, now)
        return self.store.revert(
            project_id,
            slug,
            to_revision=to_revision,
            base_revision=base_revision,
            meta=meta,
            now=now,
            guard=guard,
        )

    def log(self, project_id: str, text: str, refs: Sequence[str], meta: WriteMeta, *, now: datetime) -> Note:
        """Append one entry to the project's runlog, rotating its oldest entries out (P18.08)."""
        now = now.astimezone(UTC)
        text = text.strip()
        if not text or "\n" in text or "\r" in text:
            raise budget.MemoryBudgetError(
                "a runlog entry is one line and not empty: what this conversation learned or changed, with"
                " [[links]] to the notes that hold the detail",
                limit=budget.MAX_RUNLOG_ENTRY_BYTES,
                size=budget.size(text),
            )
        client = " ".join((meta.client_name or meta.author_kind).split())
        client = client.encode("utf-8")[:MAX_CLIENT_NAME_BYTES].decode("utf-8", errors="ignore")
        entry = f"- {now.date().isoformat()} {client}: {text}" + "".join(f" [[{ref}]]" for ref in refs)
        entry_size = budget.size(entry)
        if entry_size > budget.MAX_RUNLOG_ENTRY_BYTES:
            raise budget.MemoryBudgetError(
                f"the runlog entry would be {entry_size:,} B; an entry is at most"
                f" {budget.MAX_RUNLOG_ENTRY_BYTES:,} B: a pointer, not a transcript; shorten it and link"
                " notes",
                limit=budget.MAX_RUNLOG_ENTRY_BYTES,
                size=entry_size,
            )
        matchers = self._matchers()  # vault records opened outside the write
        with self.store.begin() as conn:
            check_entry(MemoryStore.notes_in(conn, project_id), entry)
            runlog = self.store.find_in(conn, project_id, RUNLOG_SLUG)
            if runlog is not None and runlog.status != "active":
                raise MemoryStateError("memory_state: the runlog is archived; restore it before logging")
            lines = (
                (runlog.body if runlog is not None else TEMPLATES["runlog"] + "\n").rstrip("\n").split("\n")
            )
            lines.append(entry)
            moved: dict[str, list[str]] = defaultdict(list)
            while (
                sum(1 for line in lines if line.startswith("- ")) > budget.MAX_RUNLOG_ENTRIES
                or budget.size(_body(lines)) > budget.MAX_RUNLOG_BODY_BYTES
            ):
                oldest = next(i for i, line in enumerate(lines) if line.startswith("- "))
                line = lines.pop(oldest)
                dated = _ENTRY_DATE.match(line)
                moved[dated.group(1) if dated else now.strftime("%Y-%m")].append(line)
            body = _body(lines)
            if runlog is None:
                content = NoteContent(
                    kind="runlog",
                    title="Runlog",
                    summary="One line per conversation that learned or changed something",
                    body=body,
                    links=link_targets(body),
                )
                note = self.store.create_in(
                    conn,
                    project_id,
                    RUNLOG_SLUG,
                    content,
                    meta,
                    now=now,
                    guard=self._log_guard(project_id, "create", meta, now, matchers),
                )
            else:
                content = replace(_note_content(runlog), body=body, links=link_targets(body))
                note = self.store.write_in(
                    conn,
                    runlog,
                    "update",
                    content,
                    meta,
                    now=now,
                    guard=self._log_guard(project_id, "update", meta, now, matchers),
                )
            for month in sorted(moved):
                self._rotate(conn, project_id, month, moved[month], now)
            return note

    def _rotate(
        self, conn: Connection, project_id: str, month: str, entries: list[str], now: datetime
    ) -> None:
        """Append rotated entries to the archived ``runlog-YYYY-MM`` page of their month (system revision)."""
        slug = f"runlog-{month}"
        page = self.store.find_in(conn, project_id, slug)
        if page is None:
            body = _body([f"# Runlog {month}", "", *entries])
            content = NoteContent(
                kind="runlog",
                title=f"Runlog {month}",
                summary=f"Runlog entries of {month} rotated out of the active runlog",
                body=body,
                links=link_targets(body),
            )
            guard = self._page_guard(project_id, slug, "create", now)
            self.store.create_in(
                conn, project_id, slug, content, _ROTATION, now=now, status="archived", guard=guard
            )
            return
        head = page.body.rstrip("\n").split("\n") if page.body else [f"# Runlog {month}", ""]
        body = _body([*head, *entries])
        content = replace(_note_content(page), body=body, links=link_targets(body))
        guard = self._page_guard(project_id, slug, "update", now)
        self.store.write_in(conn, page, "update", content, _ROTATION, now=now, status="archived", guard=guard)

    def _page_guard(self, project_id: str, slug: str, action: str, now: datetime) -> Guard:
        """A month page holds entries already checked and screened when they were logged: budgets only."""

        def guard(conn: Connection, values: dict[str, Any]) -> None:
            content = _content(values)
            _make_archive_room(conn, self.store, project_id, slug, budget.size(content.body), now)
            notes = MemoryStore.notes_in(conn, project_id)
            budget.check_write(notes, slug, content, status="archived", action=action)

        return guard

    def _log_guard(
        self, project_id: str, action: str, meta: WriteMeta, now: datetime, matchers: tuple[Redactor, ...]
    ) -> Guard:
        allowed = self.allowed_addresses

        def guard(conn: Connection, values: dict[str, Any]) -> None:
            notes = MemoryStore.notes_in(conn, project_id)
            content = _content(values)
            budget.check_write(notes, RUNLOG_SLUG, content, status="active", action=action)
            if meta.author_kind == "agent":
                budget.check_rate(_agent_writes(conn, project_id, meta.actor, now))
            screen(content, matchers=matchers, allowed_addresses=allowed)

        return guard

    def _guard(
        self,
        project_id: str,
        slug: str,
        action: str,
        meta: WriteMeta,
        now: datetime,
        *,
        distinct_from: tuple[str, ...] = (),
    ) -> Guard:
        matchers = () if action == "archive" else self._matchers()  # vault records opened outside the write
        allowed = self.allowed_addresses

        def guard(conn: Connection, values: dict[str, Any]) -> None:
            if values["status"] == "archived":
                _make_archive_room(conn, self.store, project_id, slug, budget.size(values["body"]), now)
            notes = MemoryStore.notes_in(conn, project_id)
            content = _content(values)
            if action != "archive":
                check_note(notes, slug, content, creating=action == "create")
            budget.check_write(notes, slug, content, status=values["status"], action=action)
            if meta.author_kind == "agent":
                budget.check_rate(_agent_writes(conn, project_id, meta.actor, now))
            if action == "create":
                check_duplicate(notes, slug, content, distinct_from=distinct_from, reason=meta.reason)
            if action != "archive":
                screen(content, matchers=matchers, allowed_addresses=allowed)

        return guard
