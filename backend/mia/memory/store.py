# SPDX-License-Identifier: AGPL-3.0-only

"""The project memory store: notes, held writes and append-only revisions in ``state.sqlite`` (P18.03).

ADR-0050. One transaction per write (``BEGIN IMMEDIATE``): the note row, its new revision and the full-text
index change together or not at all.

- Every write names the revision it read (``base_revision``); when the note's current revision differs the
  write is refused with ``memory_conflict``, naming the current revision and its author (optimistic
  concurrency; nothing is overwritten silently).
- ``revert`` writes a new revision that copies an old snapshot; history is never rewritten. Triggers of
  revision 0036 refuse UPDATE and DELETE on ``memory_revisions`` outside a project or note deletion.
- ``search`` runs FTS5 over title, summary and body of the project's current notes; the query text is split
  into words and each word is quoted, so it is data and never FTS syntax.
- Every read and write names one project (U-09); a slug of another project is not found.
- An owner's write (``author_kind`` ``owner``, the panel) is born confirmed: ``confirmed_revision`` becomes
  the new revision; any other author leaves it where it was. ``delete_in`` removes an archived note for good
  (the owner's delete, P18.16).

This is the storage layer only. Kinds, slugs and links (P18.04), budgets (P18.05), screening (P18.06) and the
write policy (P18.13, ``mia.memory.policy``) run in ``MemoryService``; its checks run as the write's
``guard``, inside the write's transaction, so two writers cannot both pass a project limit.
"""

import builtins
import json
import re
import uuid
from collections.abc import Callable, Collection
from contextlib import AbstractContextManager
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Final

from sqlalchemy import Connection, Engine, RowMapping, delete, insert, select, text, update

from mia.state.db import immediate
from mia.state.schema import (
    MEMORY_AUTHOR_KINDS,
    memory_note_deletions,
    memory_notes,
    memory_proposals,
    memory_revisions,
)

__all__ = [
    "MAX_CLIENT_NAME_BYTES",
    "Guard",
    "MemoryConflictError",
    "MemoryExistsError",
    "MemoryNotFoundError",
    "MemoryStateError",
    "MemoryStore",
    "MemoryStoreError",
    "Note",
    "NoteContent",
    "Proposal",
    "Revision",
    "WriteMeta",
]

MAX_CLIENT_NAME_BYTES: Final = 64
_SNAPSHOT: Final = (
    "kind",
    "title",
    "summary",
    "body",
    "status",
    "verified_at",
    "review_by",
    "as_of",
    "supersedes",
    "links",
)
_WORD: Final = re.compile(r"\w+")

# Called inside a write's transaction, after the write lock is taken and before anything is written, with the
# note's values as they would be after the write; it raises to refuse the write (``MemoryService``, P18.05).
type Guard = Callable[[Connection, dict[str, Any]], None]


class MemoryStoreError(ValueError):
    code = "memory_error"


class MemoryNotFoundError(MemoryStoreError):
    code = "memory_not_found"


class MemoryExistsError(MemoryStoreError):
    code = "memory_exists"


class MemoryStateError(MemoryStoreError):
    """The note is not in a state the write applies to (archive an archived note, ...)."""

    code = "memory_state"


class MemoryConflictError(MemoryStoreError):
    """The note changed since the writer read it."""

    code = "memory_conflict"

    def __init__(
        self,
        slug: str,
        base_revision: int | None,
        current_revision: int,
        author: str,
        *,
        replaced: bool = False,
    ) -> None:
        if replaced:
            message = (
                f"memory_conflict: note {slug!r} is another note than the one read (it was deleted and"
                f" created again, now at revision {current_revision} by {author}); read it again"
            )
        else:
            message = (
                f"memory_conflict: note {slug!r} is at revision {current_revision} (by {author}), not at"
                f" revision {base_revision}; read it again and write on top of revision {current_revision}"
            )
        super().__init__(message)
        self.current_revision = current_revision
        self.author = author


@dataclass(frozen=True)
class NoteContent:
    """The fields a writer sets; ``status`` is changed only by archive and restore."""

    kind: str
    title: str
    summary: str
    body: str
    verified_at: str | None = None
    review_by: str | None = None
    as_of: str | None = None
    supersedes: str | None = None
    links: tuple[str, ...] = ()


@dataclass(frozen=True)
class WriteMeta:
    """Who wrote and why: stored on every revision and proposal."""

    author_kind: str  # one of MEMORY_AUTHOR_KINDS
    actor: str | None = None  # token ID, OAuth client or panel session
    client_name: str | None = None  # self-reported; cut at 64 bytes
    reason: str | None = None  # required for agents
    sources: tuple[str, ...] = ()


@dataclass(frozen=True)
class Note:
    note_id: int
    project_id: str
    slug: str
    kind: str
    title: str
    summary: str
    body: str
    status: str
    verified_at: str | None
    review_by: str | None
    as_of: str | None
    supersedes: str | None
    links: tuple[str, ...]
    confirmed_revision: int | None
    current_revision: int
    created_at: str
    updated_at: str


@dataclass(frozen=True)
class Revision:
    note_id: int
    project_id: str
    slug: str
    revision: int
    base_revision: int | None
    action: str
    reverted_from: int | None
    kind: str
    title: str
    summary: str
    body: str
    status: str
    verified_at: str | None
    review_by: str | None
    as_of: str | None
    supersedes: str | None
    links: tuple[str, ...]
    author_kind: str
    actor: str | None
    client_name: str | None
    reason: str | None
    sources: tuple[str, ...]
    created_at: str


@dataclass(frozen=True)
class Proposal:
    proposal_id: str
    project_id: str
    slug: str
    note_id: int | None
    base_revision: int | None
    action: str
    reverted_from: int | None
    kind: str
    title: str
    summary: str
    body: str
    status: str
    links: tuple[str, ...]
    author_kind: str
    actor: str | None
    client_name: str | None
    reason: str | None
    sources: tuple[str, ...]
    created_at: str
    proposal_status: str
    verified_at: str | None = None
    review_by: str | None = None
    as_of: str | None = None
    supersedes: str | None = None
    decided_at: str | None = None
    decided_by: str | None = None
    decision_note: str | None = None
    decision_code: str | None = None  # a rejection's code (P24 review r1); NULL otherwise
    distinct_from: tuple[str, ...] = ()  # a held create's near-duplicate exception (P19 review r1)
    rotated: tuple[str, ...] = ()  # the runlog entries a held append rotated out (P19 review r2)

    @property
    def content(self) -> NoteContent:
        """The note as the held write would leave it."""
        return NoteContent(
            kind=self.kind,
            title=self.title,
            summary=self.summary,
            body=self.body,
            verified_at=self.verified_at,
            review_by=self.review_by,
            as_of=self.as_of,
            supersedes=self.supersedes,
            links=self.links,
        )


def _cut_utf8(value: str, limit: int) -> str:
    return value.encode("utf-8")[:limit].decode("utf-8", errors="ignore")


def _meta_values(meta: WriteMeta, now: datetime) -> dict[str, Any]:
    if meta.author_kind not in MEMORY_AUTHOR_KINDS:
        raise MemoryStoreError(
            f"unknown author kind {meta.author_kind!r}; one of {', '.join(MEMORY_AUTHOR_KINDS)}"
        )
    if meta.author_kind == "agent" and not (meta.reason or "").strip():
        raise MemoryStoreError("an agent write needs a reason")
    return {
        "author_kind": meta.author_kind,
        "actor": meta.actor,
        "client_name": _cut_utf8(meta.client_name, MAX_CLIENT_NAME_BYTES) if meta.client_name else None,
        "reason": meta.reason,
        "sources": json.dumps(list(meta.sources)),
        "created_at": now.isoformat(),
    }


def _content_values(content: NoteContent, status: str) -> dict[str, Any]:
    return {
        "kind": content.kind,
        "title": content.title,
        "summary": content.summary,
        "body": content.body,
        "status": status,
        "verified_at": content.verified_at,
        "review_by": content.review_by,
        "as_of": content.as_of,
        "supersedes": content.supersedes,
        "links": json.dumps(list(content.links)),
    }


def _note(row: RowMapping) -> Note:
    return Note(
        **{k: row[k] for k in Note.__dataclass_fields__ if k != "links"},
        links=tuple(json.loads(row["links"])),
    )


def _revision(row: RowMapping) -> Revision:
    skip = {"links", "sources"}
    return Revision(
        **{k: row[k] for k in Revision.__dataclass_fields__ if k not in skip},
        links=tuple(json.loads(row["links"])),
        sources=tuple(json.loads(row["sources"])),
    )


def _proposal(row: RowMapping) -> Proposal:
    skip = {"links", "sources", "distinct_from", "rotated"}
    return Proposal(
        **{k: row[k] for k in Proposal.__dataclass_fields__ if k not in skip},
        links=tuple(json.loads(row["links"])),
        sources=tuple(json.loads(row["sources"])),
        distinct_from=tuple(json.loads(row["distinct_from"] or "[]")),
        rotated=tuple(json.loads(row["rotated"] or "[]")),
    )


def _fts_query(query: str) -> str:
    """Each word of ``query`` as a quoted FTS5 string (implicit AND); never FTS syntax from the caller."""
    return " ".join(f'"{word}"' for word in _WORD.findall(query))


class MemoryStore:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    # --- reads ---------------------------------------------------------------------------------------------

    def get(self, project_id: str, slug: str) -> Note:
        with self._engine.connect() as conn:
            return self._current(conn, project_id, slug)

    def list(self, project_id: str, *, include_archived: bool = False) -> builtins.list[Note]:
        query = select(memory_notes).where(memory_notes.c.project_id == project_id)
        if not include_archived:
            query = query.where(memory_notes.c.status == "active")
        with self._engine.connect() as conn:
            return [_note(r) for r in conn.execute(query.order_by(memory_notes.c.slug)).mappings()]

    def checked(
        self, project_id: str, slug: str, base_revision: int | None, base_created_at: str | None = None
    ) -> Note:
        """``memory_conflict`` read ahead of a write's content checks (P19.30): a stale card is told it is
        stale before it is told its old text links a note that is gone. The write transaction checks again."""
        with self._engine.connect() as conn:
            return self._checked(conn, project_id, slug, base_revision, base_created_at)

    @staticmethod
    def notes_in(conn: Connection, project_id: str) -> builtins.list[Note]:
        """Every note of the project, archived included, read on ``conn`` (inside a write's transaction)."""
        query = (
            select(memory_notes).where(memory_notes.c.project_id == project_id).order_by(memory_notes.c.slug)
        )
        return [_note(r) for r in conn.execute(query).mappings()]

    def history(self, project_id: str, slug: str, *, limit: int | None = None) -> builtins.list[Revision]:
        """The note's revisions, newest first."""
        with self._engine.connect() as conn:
            note = self._current(conn, project_id, slug)
            query = (
                select(memory_revisions)
                .where(memory_revisions.c.note_id == note.note_id)
                .order_by(memory_revisions.c.revision.desc())
                .limit(limit)
            )
            return [_revision(r) for r in conn.execute(query).mappings()]

    def search(
        self, project_id: str, query: str, *, include_archived: bool = False, limit: int = 20
    ) -> builtins.list[Note]:
        match = _fts_query(query)
        if not match:
            return []
        status = "" if include_archived else "AND n.status = 'active'"
        sql = text(
            f"""SELECT n.* FROM memory_fts JOIN memory_notes n ON n.note_id = memory_fts.rowid
            WHERE memory_fts MATCH :match AND n.project_id = :project_id {status}
            ORDER BY bm25(memory_fts), n.slug LIMIT :limit"""  # noqa: S608 - constant fragments only
        )
        with self._engine.connect() as conn:
            rows = conn.execute(sql, {"match": match, "project_id": project_id, "limit": limit}).mappings()
            return [_note(r) for r in rows]

    def pending_proposals(self, project_id: str) -> builtins.list[Proposal]:
        query = (
            select(memory_proposals)
            .where(
                memory_proposals.c.project_id == project_id, memory_proposals.c.proposal_status == "pending"
            )
            .order_by(memory_proposals.c.created_at, memory_proposals.c.proposal_id)
        )
        with self._engine.connect() as conn:
            return [_proposal(r) for r in conn.execute(query).mappings()]

    def proposal_in(self, conn: Connection, project_id: str, proposal_id: str) -> Proposal:
        """One held write of the project, any status; another project's is not found (U-09)."""
        row = (
            conn.execute(
                select(memory_proposals).where(
                    memory_proposals.c.project_id == project_id, memory_proposals.c.proposal_id == proposal_id
                )
            )
            .mappings()
            .first()
        )
        if row is None:
            raise MemoryNotFoundError(
                f"memory_not_found: no held write {proposal_id!r} in project {project_id}"
            )
        return _proposal(row)

    # --- writes --------------------------------------------------------------------------------------------

    def create(
        self,
        project_id: str,
        slug: str,
        content: NoteContent,
        meta: WriteMeta,
        *,
        now: datetime,
        guard: Guard | None = None,
    ) -> Note:
        with immediate(self._engine).begin() as conn:
            return self.create_in(conn, project_id, slug, content, meta, now=now, guard=guard)

    def update(
        self,
        project_id: str,
        slug: str,
        content: NoteContent,
        *,
        base_revision: int,
        meta: WriteMeta,
        now: datetime,
        guard: Guard | None = None,
    ) -> Note:
        with immediate(self._engine).begin() as conn:
            return self.update_in(
                conn, project_id, slug, content, base_revision=base_revision, meta=meta, now=now, guard=guard
            )

    def archive(
        self,
        project_id: str,
        slug: str,
        *,
        base_revision: int,
        meta: WriteMeta,
        now: datetime,
        guard: Guard | None = None,
    ) -> Note:
        return self._set_status(project_id, slug, "archive", base_revision, meta, now, guard)

    def restore(
        self,
        project_id: str,
        slug: str,
        *,
        base_revision: int,
        meta: WriteMeta,
        now: datetime,
        guard: Guard | None = None,
    ) -> Note:
        return self._set_status(project_id, slug, "restore", base_revision, meta, now, guard)

    def revert(
        self,
        project_id: str,
        slug: str,
        *,
        to_revision: int,
        base_revision: int,
        meta: WriteMeta,
        now: datetime,
        guard: Guard | None = None,
    ) -> Note:
        """A new revision that copies the snapshot of ``to_revision``."""
        with immediate(self._engine).begin() as conn:
            return self.revert_in(
                conn,
                project_id,
                slug,
                to_revision=to_revision,
                base_revision=base_revision,
                meta=meta,
                now=now,
                guard=guard,
            )

    def propose(
        self,
        project_id: str,
        slug: str,
        content: NoteContent,
        *,
        action: str,
        base_revision: int | None,
        meta: WriteMeta,
        now: datetime,
        reverted_from: int | None = None,
    ) -> Proposal:
        """Hold a write for review (ADR-0052); the note itself is not changed."""
        with immediate(self._engine).begin() as conn:
            return self.propose_in(
                conn,
                project_id,
                slug,
                content,
                action=action,
                base_revision=base_revision,
                meta=meta,
                now=now,
                reverted_from=reverted_from,
            )

    def propose_in(
        self,
        conn: Connection,
        project_id: str,
        slug: str,
        content: NoteContent,
        *,
        action: str,
        base_revision: int | None,
        meta: WriteMeta,
        now: datetime,
        reverted_from: int | None = None,
        status: str = "active",
        distinct_from: Collection[str] = (),
        rotated: Collection[str] = (),
    ) -> Proposal:
        """Store a held write on ``conn`` (inside an open write transaction); ``status`` is the note's status
        as the write would leave it, ``distinct_from`` a held create's near-duplicate exception (only the
        slugs of the project's notes are kept: anything else the agent passed is never stored), ``rotated``
        the runlog entries a held append rotated out."""
        author = _meta_values(meta, now)
        note_id = conn.execute(
            select(memory_notes.c.note_id).where(
                memory_notes.c.project_id == project_id, memory_notes.c.slug == slug
            )
        ).scalar()
        if distinct_from:
            slugs = set(
                conn.execute(
                    select(memory_notes.c.slug).where(memory_notes.c.project_id == project_id)
                ).scalars()
            )
            distinct_from = [s for s in dict.fromkeys(distinct_from) if s in slugs]
        proposal_id = f"mem-{uuid.uuid4().hex}"
        conn.execute(
            insert(memory_proposals).values(
                proposal_id=proposal_id,
                project_id=project_id,
                slug=slug,
                note_id=note_id,
                base_revision=base_revision,
                action=action,
                reverted_from=reverted_from,
                proposal_status="pending",
                distinct_from=json.dumps(list(distinct_from)) if distinct_from else None,
                rotated=json.dumps(list(rotated)) if rotated else None,
                **_content_values(content, status),
                **author,
            )
        )
        row = (
            conn.execute(select(memory_proposals).where(memory_proposals.c.proposal_id == proposal_id))
            .mappings()
            .one()
        )
        return _proposal(row)

    # --- several writes in one transaction (runlog rotation, P18.08) ----------------------------------------

    def begin(self) -> AbstractContextManager[Connection]:
        """A ``BEGIN IMMEDIATE`` transaction for several writes that change together or not at all."""
        return immediate(self._engine).begin()

    def find_in(self, conn: Connection, project_id: str, slug: str) -> Note | None:
        row = (
            conn.execute(
                select(memory_notes).where(
                    memory_notes.c.project_id == project_id, memory_notes.c.slug == slug
                )
            )
            .mappings()
            .first()
        )
        return None if row is None else _note(row)

    def create_in(
        self,
        conn: Connection,
        project_id: str,
        slug: str,
        content: NoteContent,
        meta: WriteMeta,
        *,
        now: datetime,
        status: str = "active",
        guard: Guard | None = None,
    ) -> Note:
        """Create a note on ``conn`` (inside an open write transaction)."""
        author = _meta_values(meta, now)
        values = _content_values(content, status)
        if self.find_in(conn, project_id, slug) is not None:
            raise MemoryExistsError(f"memory_exists: note {slug!r} already exists; edit it instead")
        if guard is not None:
            guard(conn, values)
        key = conn.execute(
            insert(memory_notes).values(
                project_id=project_id,
                slug=slug,
                current_revision=1,
                confirmed_revision=1 if meta.author_kind == "owner" else None,
                created_at=author["created_at"],
                updated_at=author["created_at"],
                **values,
            )
        ).inserted_primary_key
        if key is None:  # pragma: no cover - SQLite always reports the rowid
            raise MemoryStoreError("the note row was not created")
        note_id = int(key[0])
        self._fts_insert(conn, note_id, values)
        self._append(conn, note_id, project_id, slug, 1, None, "create", None, values, author)
        return self._current(conn, project_id, slug)

    def write_in(
        self,
        conn: Connection,
        note: Note,
        action: str,
        content: NoteContent,
        meta: WriteMeta,
        *,
        now: datetime,
        status: str | None = None,
        guard: Guard | None = None,
    ) -> Note:
        """Write a new revision of ``note`` (as read on ``conn``, inside an open write transaction)."""
        values = _content_values(content, note.status if status is None else status)
        return self._write(conn, note, action, values, meta, now, guard=guard)

    def update_in(
        self,
        conn: Connection,
        project_id: str,
        slug: str,
        content: NoteContent,
        *,
        base_revision: int,
        meta: WriteMeta,
        now: datetime,
        guard: Guard | None = None,
        base_created_at: str | None = None,
    ) -> Note:
        """``update`` on ``conn`` (inside an open write transaction). ``base_created_at``, when given, is the
        ``created_at`` of the note the writer read: another note under the slug is ``memory_conflict``."""
        note = self._checked(conn, project_id, slug, base_revision, base_created_at)
        values = _content_values(content, note.status)
        return self._write(conn, note, "update", values, meta, now, guard=guard)

    def revert_in(
        self,
        conn: Connection,
        project_id: str,
        slug: str,
        *,
        to_revision: int,
        base_revision: int,
        meta: WriteMeta,
        now: datetime,
        guard: Guard | None = None,
    ) -> Note:
        """``revert`` on ``conn`` (inside an open write transaction)."""
        note = self._checked(conn, project_id, slug, base_revision)
        old = (
            conn.execute(
                select(memory_revisions).where(
                    memory_revisions.c.note_id == note.note_id, memory_revisions.c.revision == to_revision
                )
            )
            .mappings()
            .first()
        )
        if old is None:
            raise MemoryNotFoundError(f"memory_not_found: note {slug!r} has no revision {to_revision}")
        values = {k: old[k] for k in _SNAPSHOT}
        return self._write(conn, note, "revert", values, meta, now, reverted_from=to_revision, guard=guard)

    def set_status_in(
        self,
        conn: Connection,
        project_id: str,
        slug: str,
        action: str,
        *,
        base_revision: int,
        meta: WriteMeta,
        now: datetime,
        guard: Guard | None = None,
        base_created_at: str | None = None,
    ) -> Note:
        """``archive`` or ``restore`` (``action``) on ``conn`` (inside an open write transaction);
        ``base_created_at`` as in ``update_in``."""
        status = {"archive": "archived", "restore": "active"}[action]
        note = self._checked(conn, project_id, slug, base_revision, base_created_at)
        if note.status == status:
            raise MemoryStateError(f"memory_state: note {slug!r} is already {status}")
        values = {k: getattr(note, k) for k in _SNAPSHOT}
        values["links"] = json.dumps(list(note.links))
        values["status"] = status
        return self._write(conn, note, action, values, meta, now, guard=guard)

    def delete_in(
        self,
        conn: Connection,
        project_id: str,
        slug: str,
        *,
        base_revision: int,
        decided_by: str | None,
        now: datetime,
    ) -> Note:
        """Remove an archived note for good on ``conn`` (the owner's delete, P18.16): the note, its revisions
        and its full-text row; its pending held writes are closed as rejected. The note is named in
        ``memory_note_deletions`` only while this runs, so the revision triggers let its revisions go."""
        note = self._checked(conn, project_id, slug, base_revision)
        if note.status != "archived":
            raise MemoryStateError(
                f"memory_state: note {slug!r} is active; only an archived note can be deleted:"
                " archive it first"
            )
        conn.execute(insert(memory_note_deletions).values(note_id=note.note_id))
        self._fts_delete(conn, note)
        conn.execute(delete(memory_revisions).where(memory_revisions.c.note_id == note.note_id))
        conn.execute(delete(memory_notes).where(memory_notes.c.note_id == note.note_id))
        conn.execute(delete(memory_note_deletions).where(memory_note_deletions.c.note_id == note.note_id))
        conn.execute(
            update(memory_proposals)
            .where(
                memory_proposals.c.project_id == project_id,
                memory_proposals.c.slug == slug,
                memory_proposals.c.proposal_status == "pending",
            )
            .values(
                proposal_status="rejected",
                decided_at=now.isoformat(),
                decided_by=decided_by,
                decision_note="the owner deleted the note",
            )
        )
        return note

    def confirm_in(self, conn: Connection, note: Note) -> Note:
        """Record that a person confirmed ``note``'s current revision (P19.04). The text does not change, so
        no revision is written; ``confirmed_revision`` is the note row's own field."""
        conn.execute(
            update(memory_notes)
            .where(memory_notes.c.note_id == note.note_id)
            .values(confirmed_revision=note.current_revision)
        )
        return self._current(conn, note.project_id, note.slug)

    def decide_in(
        self,
        conn: Connection,
        proposal: Proposal,
        status: str,
        *,
        decided_by: str | None,
        now: datetime,
        note: str | None,
        code: str | None = None,
    ) -> Proposal:
        """Close a pending held write as ``approved`` or ``rejected`` (the owner's decision, P19.04); a
        rejection may carry its code (P24 review r1)."""
        if status not in ("approved", "rejected"):
            raise MemoryStoreError(f"unknown decision {status!r}")
        conn.execute(
            update(memory_proposals)
            .where(memory_proposals.c.proposal_id == proposal.proposal_id)
            .values(
                proposal_status=status,
                decided_at=now.isoformat(),
                decided_by=decided_by,
                decision_note=note,
                decision_code=code if status == "rejected" else None,
            )
        )
        return self.proposal_in(conn, proposal.project_id, proposal.proposal_id)

    def checked_in(self, conn: Connection, project_id: str, slug: str, base_revision: int | None) -> Note:
        """The note as read on ``conn``; ``memory_conflict`` when it is not at ``base_revision``."""
        return self._checked(conn, project_id, slug, base_revision)

    # --- internals -----------------------------------------------------------------------------------------

    def _set_status(
        self,
        project_id: str,
        slug: str,
        action: str,
        base_revision: int,
        meta: WriteMeta,
        now: datetime,
        guard: Guard | None,
    ) -> Note:
        with immediate(self._engine).begin() as conn:
            return self.set_status_in(
                conn, project_id, slug, action, base_revision=base_revision, meta=meta, now=now, guard=guard
            )

    def _current(self, conn: Connection, project_id: str, slug: str) -> Note:
        row = (
            conn.execute(
                select(memory_notes).where(
                    memory_notes.c.project_id == project_id, memory_notes.c.slug == slug
                )
            )
            .mappings()
            .first()
        )
        if row is None:
            raise MemoryNotFoundError(f"memory_not_found: no note {slug!r} in project {project_id}")
        return _note(row)

    def _checked(
        self,
        conn: Connection,
        project_id: str,
        slug: str,
        base_revision: int | None,
        base_created_at: str | None = None,
    ) -> Note:
        """The note at ``base_revision``; with ``base_created_at`` also the very note created then: a note
        deleted and created again under the slug starts at revision 1 too (P19 review r1)."""
        note = self._current(conn, project_id, slug)
        replaced = base_created_at is not None and note.created_at != base_created_at
        if replaced or note.current_revision != base_revision:
            last = conn.execute(
                select(memory_revisions.c.author_kind, memory_revisions.c.client_name).where(
                    memory_revisions.c.note_id == note.note_id,
                    memory_revisions.c.revision == note.current_revision,
                )
            ).one()
            author = f"{last.author_kind} ({last.client_name})" if last.client_name else last.author_kind
            raise MemoryConflictError(slug, base_revision, note.current_revision, author, replaced=replaced)
        return note

    def _write(
        self,
        conn: Connection,
        note: Note,
        action: str,
        values: dict[str, Any],
        meta: WriteMeta,
        now: datetime,
        *,
        reverted_from: int | None = None,
        guard: Guard | None = None,
    ) -> Note:
        author = _meta_values(meta, now)
        if guard is not None:
            guard(conn, values)
        revision = note.current_revision + 1
        confirmed = revision if meta.author_kind == "owner" else note.confirmed_revision
        self._fts_delete(conn, note)
        conn.execute(
            update(memory_notes)
            .where(memory_notes.c.note_id == note.note_id)
            .values(
                current_revision=revision,
                confirmed_revision=confirmed,
                updated_at=author["created_at"],
                **values,
            )
        )
        self._fts_insert(conn, note.note_id, values)
        self._append(
            conn,
            note.note_id,
            note.project_id,
            note.slug,
            revision,
            note.current_revision,
            action,
            reverted_from,
            values,
            author,
        )
        return self._current(conn, note.project_id, note.slug)

    @staticmethod
    def _append(
        conn: Connection,
        note_id: int,
        project_id: str,
        slug: str,
        revision: int,
        base_revision: int | None,
        action: str,
        reverted_from: int | None,
        values: dict[str, Any],
        author: dict[str, Any],
    ) -> None:
        conn.execute(
            insert(memory_revisions).values(
                note_id=note_id,
                project_id=project_id,
                slug=slug,
                revision=revision,
                base_revision=base_revision,
                action=action,
                reverted_from=reverted_from,
                **values,
                **author,
            )
        )

    @staticmethod
    def _fts_insert(conn: Connection, note_id: int, values: dict[str, Any]) -> None:
        conn.execute(
            text(
                "INSERT INTO memory_fts (rowid, title, summary, body) VALUES (:id, :title, :summary, :body)"
            ),
            {"id": note_id, "title": values["title"], "summary": values["summary"], "body": values["body"]},
        )

    @staticmethod
    def _fts_delete(conn: Connection, note: Note) -> None:
        """Remove the note's indexed text; an external-content index needs the exact old values."""
        conn.execute(
            text(
                "INSERT INTO memory_fts (memory_fts, rowid, title, summary, body)"
                " VALUES ('delete', :id, :title, :summary, :body)"
            ),
            {"id": note.note_id, "title": note.title, "summary": note.summary, "body": note.body},
        )
