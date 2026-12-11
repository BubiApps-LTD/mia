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
5. the checks later tasks plug in here (figures P18.07, duplicates P18.09).

A refused write raises the check's error and changes nothing. Every write names one project (U-09).
"""

import json
from collections.abc import Collection
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import Connection, Engine, func, select, union_all

from mia.memory import budget
from mia.memory.kinds import check_note
from mia.memory.screen import screen, vault_matcher
from mia.memory.store import Guard, MemoryStore, Note, NoteContent, WriteMeta
from mia.state.schema import memory_proposals, memory_revisions
from mia.vault import REDACTOR, Redactor, Vault

__all__ = ["MemoryService"]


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
        self, project_id: str, slug: str, content: NoteContent, meta: WriteMeta, *, now: datetime
    ) -> Note:
        now = now.astimezone(UTC)
        checked = check_note(self.store.list(project_id, include_archived=True), slug, content, creating=True)
        guard = self._guard(project_id, slug, "create", meta, now)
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
    ) -> Note:
        now = now.astimezone(UTC)
        checked = check_note(
            self.store.list(project_id, include_archived=True), slug, content, creating=False
        )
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

    def _guard(self, project_id: str, slug: str, action: str, meta: WriteMeta, now: datetime) -> Guard:
        matchers = () if action == "archive" else self._matchers()  # vault records opened outside the write
        allowed = self.allowed_addresses

        def guard(conn: Connection, values: dict[str, Any]) -> None:
            notes = MemoryStore.notes_in(conn, project_id)
            content = _content(values)
            if action != "archive":
                check_note(notes, slug, content, creating=action == "create")
            budget.check_write(notes, slug, content, status=values["status"], action=action)
            if meta.author_kind == "agent":
                budget.check_rate(_agent_writes(conn, project_id, meta.actor, now))
            if action != "archive":
                screen(content, matchers=matchers, allowed_addresses=allowed)

        return guard
