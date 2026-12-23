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
6. figures (``mia.memory.figures.check_figures``, P18.07, ADR-0053): a body line with a figure (a number next
   to a metric word, or a currency amount) must hold ``as of YYYY-MM-DD`` and a source; archive skips it like
   screening.

Verification dates (P18.09): a create, a person's (owner's) write and an update with ``verified=True`` set
``verified_at`` to today and ``review_by`` to its default (``mia.memory.freshness.review_by``); an import
keeps the dates it carries; any other write keeps the note's dates, so an agent cannot set or move them
silently. Approving a held update keeps the dates it was held with (P19.17).

A refused write raises the check's error and changes nothing. Every write names one project (U-09).

Sources (P18.13): an agent's create or update names at least one source that is not another note
(``conversation``, ``sql:<query_id>``, ``repo:<owner/name>:<path>``, ``<source> UI``); ``[[slug]]``,
``memory:``/``note:`` references and the project's own slugs do not count (``memory_source``).

Routing (P18.13, ADR-0052): the ``route_*`` methods and ``request_delete`` are the agent paths (the MCP write
tools). Each asks ``mia.memory.policy.held`` whether the write lands at once or waits for the owner. A held
write runs the whole pipeline, including the write itself, inside a savepoint that is rolled back, and then
stores the note as the write would have left it as a proposal in the same transaction: a write the pipeline
refuses stores nothing, and the note itself never changes. ``request_delete`` (archived notes only) is
always a proposal.

Review (P19.04, ADR-0052): ``confirm``, ``approve`` and ``reject`` are the owner's, panel-only; no memory tool
calls them. ``approve`` runs a held write again through the same pipeline against the note as it is now (a
moved base is ``memory_conflict``) and confirms the note at the result.

Runlog (P18.08): ``log`` appends one ``- YYYY-MM-DD <client>: text [[refs]]`` entry to the ``runlog`` note as
a revision by its author. When the runlog would pass 20 entries or 6,000 B, its oldest entries move to the
archived ``runlog-YYYY-MM`` page of their month as system revisions, in the same transaction. Whenever a write
would leave the project's archived notes over 1,000,000 B, the oldest archived runlog month is dropped first:
a system revision (action ``delete``) empties its body; when no month is left the write is refused with
"delete an archived note".
"""

import json
import re
import unicodedata
from collections import Counter, defaultdict
from collections.abc import Callable, Collection, Iterator, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime
from typing import Any, Final

from sqlalchemy import Connection, Engine, exists, func, select, union_all

from mia.memory import budget, policy
from mia.memory import settings as memory_settings
from mia.memory.figures import check_figures
from mia.memory.freshness import check_duplicate, review_by
from mia.memory.kinds import (
    GENERATED_PAGES,
    TEMPLATES,
    MemoryLinkError,
    check_entry,
    check_note,
    link_targets,
)
from mia.memory.screen import Finding, MemoryScreenError, find, screen, screen_secrets, vault_matcher
from mia.memory.store import (
    MAX_CLIENT_NAME_BYTES,
    Guard,
    MemoryConflictError,
    MemoryStateError,
    MemoryStore,
    MemoryStoreError,
    Note,
    NoteContent,
    Proposal,
    WriteMeta,
)
from mia.state.schema import memory_proposals, memory_revisions
from mia.vault import REDACTOR, Redactor, Vault

__all__ = [
    "RUNLOG_SLUG",
    "ImportEntry",
    "ImportNote",
    "Imported",
    "MemoryEditError",
    "MemoryService",
    "MemorySourceError",
    "Outcome",
]

RUNLOG_SLUG: Final = "runlog"
_ENTRY_DATE: Final = re.compile(r"^- (\d{4}-(?:0[1-9]|1[0-2]))-\d{2} ")
_ROTATION: Final = WriteMeta(author_kind="system", reason="runlog rotation", sources=("runlog",))
_ARCHIVE_CAP: Final = WriteMeta(
    author_kind="system", reason="archive cap: oldest runlog month dropped", sources=("runlog",)
)


_NOTE_SOURCE: Final = re.compile(r"^(?:\[\[.*\]\]|(?:memory|note|mia://memory)[:/].*)$", re.IGNORECASE)


class MemorySourceError(MemoryStoreError):
    """An agent write names no source outside the memory itself."""

    code = "memory_source"


class MemoryEditError(MemoryStoreError):
    """An edit's ``old_text`` does not occur exactly once in the note's body."""

    code = "memory_edit"


def _one_line(value: str) -> bool:
    """True when ``value`` holds no control character (``\n``, ``\r``, ``\x85`` among them) and no Unicode
    line or paragraph separator (P18.17)."""
    return not any(unicodedata.category(ch) in ("Cc", "Zl", "Zp") for ch in value)


def _lines_of(body: str, old_text: str) -> list[int]:
    lines: list[int] = []
    start = body.find(old_text) if old_text else -1
    while start != -1:
        lines.append(body.count("\n", 0, start) + 1)
        start = body.find(old_text, start + 1)
    return lines


@dataclass(frozen=True)
class Outcome:
    """What a routed write did: ``proposal`` is set when it is held for the owner's review; ``note`` is the
    note after the write, or, when held, the note as it stays (``None`` when the held write creates it)."""

    note: Note | None
    proposal: Proposal | None

    @property
    def held(self) -> bool:
        return self.proposal is not None


@dataclass(frozen=True)
class ImportNote:
    """One imported file as a note (P19.07, ``mia.memory.importer``): its path in the file set, the slug it
    maps to, its content and the status it comes in with (``archived`` for files under ``archive/``)."""

    path: str
    slug: str
    content: NoteContent
    status: str = "active"


@dataclass(frozen=True)
class ImportEntry:
    """One runlog entry line of an imported ``runlog.md`` (``- YYYY-MM-DD client: text``) and its line."""

    path: str
    line: int
    text: str


@dataclass(frozen=True)
class Imported:
    """What the import did with one note or runlog entry: ``create``, ``update`` or ``append`` (accepted;
    ``proposal`` set when held for the owner), ``skip`` (the content is already there) or ``refuse``
    (``error`` names the rule)."""

    path: str
    slug: str
    line: int | None
    outcome: str
    note: Note | None = None
    proposal: Proposal | None = None
    error: MemoryStoreError | None = None


def _same(note: Note, content: NoteContent) -> bool:
    """Whether an imported note's content equals the stored note's (dates only when the file carries them)."""
    return (
        note.kind == content.kind
        and note.title == content.title
        and note.summary == content.summary
        and note.body == content.body
        and note.as_of == content.as_of
        and note.supersedes == content.supersedes
        and (content.verified_at is None or note.verified_at == content.verified_at)
        and (content.review_by is None or note.review_by == content.review_by)
    )


def _as_active(notes: Sequence[Note]) -> list[Note]:
    """Every note as if active: an archived import (or an old runlog entry) may link an archived note."""
    return [n if n.status == "active" else replace(n, status="active") for n in notes]


def _check_sources(meta: WriteMeta, notes: Sequence[Note]) -> None:
    if meta.author_kind != "agent":
        return
    slugs = {n.slug for n in notes}
    outside = [
        s for s in meta.sources if s.strip() and not _NOTE_SOURCE.match(s.strip()) and s.strip() not in slugs
    ]
    if not outside:
        raise MemorySourceError(
            "memory_source: an agent write needs at least one source that is not another note:"
            " conversation, sql:<query_id>, repo:<owner/name>:<path> or '<source> UI'"
        )


type _Op = Callable[[Connection], Note]

# The runlog entries ``_append_entry`` rotated out while a held write is previewed (``_land``): the append
# itself is the only place that knows which entries it moved, so a held write records them from there,
# whatever path (memory_log, import) held it (P19 review r3).
_ROTATED: ContextVar[list[str] | None] = ContextVar("mia_memory_rotated", default=None)


@contextmanager
def _recording_rotation() -> Iterator[list[str]]:
    rotated: list[str] = []
    token = _ROTATED.set(rotated)
    try:
        yield rotated
    finally:
        _ROTATED.reset(token)


def _owner_only(meta: WriteMeta, what: str) -> None:
    if meta.author_kind != "owner":
        raise MemoryStateError(f"memory_state: only the owner {what}, in the panel (ADR-0052)")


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
    content: NoteContent,
    meta: WriteMeta,
    existing: Note | None,
    now: datetime,
    *,
    verified: bool,
    held: bool = False,
) -> NoteContent:
    """``content`` with the verification dates this write may set (P18.09). ``held`` is the approval of a
    held agent update (P19.17): its snapshot already carries the dates the write set when it was held (the
    note's own, or fresh ones for ``verified: true``), and the base-revision check guarantees the note has
    not moved since, so those dates are kept as held."""
    if held and existing is not None and content.verified_at is not None:
        return content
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
    """Agent writes (revisions and held writes) of ``actor`` to the project in the hour before ``now``; an
    agent's ``memory_import`` writes as ``import`` under its token and counts too (P19 review r1).

    A held write counts once, at its submission: the revision its approval writes under the agent's name
    (created at the proposal's ``decided_at``, same project, slug and actor) is not counted again (P19.18)."""
    since = (now - budget.RATE_WINDOW).isoformat()
    kinds = ("agent",) if actor is None else ("agent", "import")
    parts = []
    for table in (memory_revisions, memory_proposals):
        actor_match = table.c.actor.is_(None) if actor is None else table.c.actor == actor
        query = select(table.c.created_at).where(
            table.c.project_id == project_id,
            table.c.author_kind.in_(kinds),
            actor_match,
            table.c.created_at > since,
        )
        if table is memory_revisions:
            approved = memory_proposals
            query = query.where(
                ~exists().where(
                    approved.c.project_id == table.c.project_id,
                    approved.c.slug == table.c.slug,
                    approved.c.proposal_status == "approved",
                    approved.c.author_kind == table.c.author_kind,
                    approved.c.actor.is_(None) if actor is None else approved.c.actor == actor,
                    approved.c.decided_at == table.c.created_at,
                )
            )
        parts.append(query)
    writes = union_all(*parts).subquery()
    return int(conn.execute(select(func.count()).select_from(writes)).scalar_one())


class MemoryService:
    """The write pipeline. ``vault`` is the app's vault: every write screens against all of its records, so a
    production service always gets one (without it only the process redactor's values are matched).
    ``allowed_addresses`` are extra support e-mail addresses screening lets through, on top of the project's
    allow-listed support address; ``review_every_write`` overrides a project's **Review every agent write**
    setting. Both default to the project's memory settings (P19.05, ``mia.memory.settings``)."""

    def __init__(
        self,
        engine: Engine,
        *,
        vault: Vault | None = None,
        allowed_addresses: Collection[str] = (),
        review_every_write: Callable[[str], bool] | None = None,
    ) -> None:
        self.store = MemoryStore(engine)
        self.vault = vault
        self.allowed_addresses = tuple(allowed_addresses)
        self._engine = engine
        self._review_every_write = review_every_write or (
            lambda project_id: memory_settings.load(engine, project_id).review_every_write
        )

    def _allowed(self, project_id: str) -> tuple[str, ...]:
        """The addresses screening lets through for this project (read before the write transaction)."""
        return (*self.allowed_addresses, *memory_settings.load(self._engine, project_id).allowed_addresses)

    def _matchers(self) -> tuple[Redactor, ...]:
        return (REDACTOR,) if self.vault is None else (REDACTOR, vault_matcher(self.vault))

    # --- operations: each runs inside one write transaction ------------------------------------------------

    def _create_op(
        self,
        project_id: str,
        slug: str,
        content: NoteContent,
        meta: WriteMeta,
        now: datetime,
        distinct_from: Collection[str],
        *,
        rated: bool = True,
        status: str = "active",
    ) -> _Op:
        """``status`` ``archived`` is an approved held import of an archived file (P19 review r1): it lands
        archived, links checked as an archived note's are."""
        content = _dated(content, meta, None, now, verified=False)
        notes = self.store.list(project_id, include_archived=True)
        _check_sources(meta, notes)
        checked = check_note(notes if status == "active" else _as_active(notes), slug, content, creating=True)
        guard = self._guard(
            project_id, slug, "create", meta, now, distinct_from=tuple(distinct_from), rated=rated
        )
        return lambda conn: self.store.create_in(
            conn, project_id, slug, checked, meta, now=now, status=status, guard=guard
        )

    def _update_op(
        self,
        project_id: str,
        slug: str,
        content: NoteContent,
        base_revision: int,
        meta: WriteMeta,
        now: datetime,
        verified: bool,
        *,
        rated: bool = True,
        held: bool = False,
        base_created_at: str | None = None,
    ) -> _Op:
        notes = self.store.list(project_id, include_archived=True)
        _check_sources(meta, notes)
        existing = next((n for n in notes if n.slug == slug), None)
        if existing is not None and base_created_at is not None:
            # P19.30: a replaced note is memory_conflict before its old text's links are checked
            self.store.checked(project_id, slug, base_revision, base_created_at)
        content = _dated(content, meta, existing, now, verified=verified, held=held)
        checked = check_note(notes, slug, content, creating=False)
        guard = self._guard(project_id, slug, "update", meta, now, rated=rated)
        return lambda conn: self.store.update_in(
            conn,
            project_id,
            slug,
            checked,
            base_revision=base_revision,
            meta=meta,
            now=now,
            guard=guard,
            base_created_at=base_created_at,
        )

    def _status_op(
        self,
        project_id: str,
        slug: str,
        action: str,
        base_revision: int,
        meta: WriteMeta,
        now: datetime,
        *,
        rated: bool = True,
        base_created_at: str | None = None,
    ) -> _Op:
        guard = self._guard(project_id, slug, action, meta, now, rated=rated)
        return lambda conn: self.store.set_status_in(
            conn,
            project_id,
            slug,
            action,
            base_revision=base_revision,
            meta=meta,
            now=now,
            guard=guard,
            base_created_at=base_created_at,
        )

    def _revert_op(
        self,
        project_id: str,
        slug: str,
        to_revision: int,
        base_revision: int,
        meta: WriteMeta,
        now: datetime,
        *,
        rated: bool = True,
    ) -> _Op:
        guard = self._guard(project_id, slug, "revert", meta, now, rated=rated)
        return lambda conn: self.store.revert_in(
            conn,
            project_id,
            slug,
            to_revision=to_revision,
            base_revision=base_revision,
            meta=meta,
            now=now,
            guard=guard,
        )

    def _apply(self, op: _Op) -> Note:
        with self.store.begin() as conn:
            return op(conn)

    # --- direct writes (owner, import, system; agents through route_*) -------------------------------------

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
        return self._apply(self._create_op(project_id, slug, content, meta, now, distinct_from))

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
        base_created_at: str | None = None,
    ) -> Note:
        """Replace a note's content. ``verified`` (``memory_edit``'s ``verified: true``) moves ``verified_at``
        to today. ``base_created_at``, when given, names the note read by its ``created_at``: a note deleted
        and created again under the slug is ``memory_conflict`` even at the same revision (P19 review r1)."""
        now = now.astimezone(UTC)
        return self._apply(
            self._update_op(
                project_id, slug, content, base_revision, meta, now, verified, base_created_at=base_created_at
            )
        )

    def archive(
        self,
        project_id: str,
        slug: str,
        *,
        base_revision: int,
        meta: WriteMeta,
        now: datetime,
        base_created_at: str | None = None,
    ) -> Note:
        now = now.astimezone(UTC)
        return self._apply(
            self._status_op(
                project_id, slug, "archive", base_revision, meta, now, base_created_at=base_created_at
            )
        )

    def restore(
        self,
        project_id: str,
        slug: str,
        *,
        base_revision: int,
        meta: WriteMeta,
        now: datetime,
        base_created_at: str | None = None,
    ) -> Note:
        now = now.astimezone(UTC)
        return self._apply(
            self._status_op(
                project_id, slug, "restore", base_revision, meta, now, base_created_at=base_created_at
            )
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
        return self._apply(self._revert_op(project_id, slug, to_revision, base_revision, meta, now))

    def edited(
        self, project_id: str, slug: str, old_text: str, new_text: str, *, base_revision: int
    ) -> NoteContent:
        """The note's content with ``old_text`` replaced by ``new_text`` (``memory_edit`` and the panel's
        edit, P18.16): the note must be at ``base_revision`` (else ``memory_conflict``) and ``old_text``
        must occur exactly once in its body (else ``memory_edit``, with the lines it was found on). Writes
        nothing."""
        note = self.store.get(project_id, slug)
        if note.current_revision != base_revision:
            last = self.store.history(project_id, slug, limit=1)[0]
            author = f"{last.author_kind} ({last.client_name})" if last.client_name else last.author_kind
            raise MemoryConflictError(slug, base_revision, note.current_revision, author)
        found = _lines_of(note.body, old_text)
        if not found:
            raise MemoryEditError(
                f"memory_edit: old_text does not occur in the body of note {slug!r}; no change was made; read"
                " the note again and copy the text exactly"
            )
        if len(found) > 1:
            raise MemoryEditError(
                f"memory_edit: old_text occurs {len(found)} times in the body of note {slug!r} (lines"
                f" {', '.join(map(str, found))}); no change was made; include more of the surrounding text to"
                " make it unique"
            )
        return NoteContent(
            kind=note.kind,
            title=note.title,
            summary=note.summary,
            body=note.body.replace(old_text, new_text, 1),
            verified_at=note.verified_at,
            review_by=note.review_by,
            as_of=note.as_of,
            supersedes=note.supersedes,
        )

    def delete(
        self, project_id: str, slug: str, *, base_revision: int, meta: WriteMeta, now: datetime
    ) -> Note:
        """The owner's delete of an archived note (P18.16): applied at once, it is the approval (ADR-0052).
        Agents ask with ``request_delete``, which only stores a proposal."""
        if meta.author_kind != "owner":
            raise MemoryStateError(
                "memory_state: only the owner deletes a note; agents ask with memory_delete"
            )
        now = now.astimezone(UTC)
        with self.store.begin() as conn:
            return self.store.delete_in(
                conn, project_id, slug, base_revision=base_revision, decided_by=meta.actor, now=now
            )

    # --- the owner's review (P19.04, ADR-0052): panel-only, no memory tool does these ---------------------

    def confirm(self, project_id: str, slug: str, *, base_revision: int, meta: WriteMeta) -> Note:
        """The owner confirms the note's current revision (``base_revision``, else ``memory_conflict``): from
        now on an agent's change to it is held for review. Writes no revision: the text does not change."""
        _owner_only(meta, "confirms a note")
        with self.store.begin() as conn:
            return self.store.confirm_in(conn, self.store.checked_in(conn, project_id, slug, base_revision))

    def approve(
        self,
        project_id: str,
        proposal_id: str,
        meta: WriteMeta,
        *,
        now: datetime,
        content: NoteContent | None = None,
    ) -> tuple[Proposal, Note | None]:
        """Apply a pending held write as a revision through the whole pipeline, then close it as approved.

        Without ``content`` the revision is the agent's (its author, client, reason and sources, as held) and
        the note is confirmed at it: the owner approved exactly that text; a held update keeps the
        verification date and review deadline it was held with (P19.17). With ``content`` ("Edit and
        approve", a held create or update only) the owner's text is written as the owner's revision, born
        confirmed. The proposal's ``base_revision`` is the write's base: when the note moved since, the
        approval is refused with ``memory_conflict`` (a held create of a slug that now exists with
        ``memory_exists``) and the proposal stays pending. A refusal of any check changes nothing. An
        approved ``delete`` removes the archived note as the owner's delete does; the note returned is then
        ``None``."""
        _owner_only(meta, "approves a held write")
        now = now.astimezone(UTC)
        with self.store.begin() as conn:
            proposal = self._pending_in(conn, project_id, proposal_id)
        if proposal.rotated:
            # A proposal held before P19.16 may carry an entry that rotated out unscreened: every rotated
            # entry is screened on its own before it can reach a month page (P19.22), with the matchers and
            # allowed addresses of today; a finding refuses the approval and the proposal stays pending.
            findings = find(
                NoteContent(kind="runlog", title="", summary="", body="\n".join(proposal.rotated)),
                matchers=self._matchers(),
                allowed_addresses=self._allowed(project_id),
            )
            if findings:
                raise MemoryScreenError([Finding("rotated", f.line, f.rule) for f in findings])
        agent = WriteMeta(
            author_kind=proposal.author_kind,
            actor=proposal.actor,
            client_name=proposal.client_name,
            reason=proposal.reason,
            sources=proposal.sources,
        )
        slug, base, action = proposal.slug, proposal.base_revision, proposal.action
        op: _Op | None
        if content is not None:
            if action not in ("create", "update"):
                raise MemoryStateError(
                    f"memory_state: a held {action} is approved or rejected as it is; only a held create or"
                    " update can be edited before it is approved"
                )
            content = replace(content, kind=proposal.kind)
            op = (
                self._create_op(
                    project_id, slug, content, meta, now, proposal.distinct_from, status=proposal.status
                )
                if action == "create"
                else self._update_op(project_id, slug, content, base or 0, meta, now, False)
            )
        elif action == "create":
            op = self._create_op(
                project_id,
                slug,
                proposal.content,
                agent,
                now,
                proposal.distinct_from,
                rated=False,
                status=proposal.status,
            )
        elif action == "update":
            op = self._update_op(
                project_id, slug, proposal.content, base or 0, agent, now, False, rated=False, held=True
            )
        elif action in ("archive", "restore"):
            op = self._status_op(project_id, slug, action, base or 0, agent, now, rated=False)
        elif action == "revert":
            op = self._revert_op(
                project_id, slug, proposal.reverted_from or 0, base or 0, agent, now, rated=False
            )
        else:  # delete
            op = None
        with self.store.begin() as conn:
            proposal = self._pending_in(conn, project_id, proposal_id)  # not decided in between
            note: Note | None
            if op is None:
                self.store.delete_in(
                    conn, project_id, slug, base_revision=base or 0, decided_by=meta.actor, now=now
                )
                note = None
            else:
                note = op(conn)
                if proposal.rotated:
                    # a held append stored the runlog after its rotation: move the entries it rotated out
                    # to their month pages, as the append would have, also when the owner edited the
                    # held text. An entry the owner put back stays in the runlog: the approved runlog holds
                    # it once more than the held text. Counted per occurrence, so an identical line that
                    # is still in the runlog does not keep a rotated one from its month page (P19 review
                    # r1, r2, r3).
                    put_back = Counter(budget.runlog_entries(note.body)) - Counter(
                        budget.runlog_entries(proposal.content.body)
                    )
                    moved: dict[str, list[str]] = defaultdict(list)
                    for line in proposal.rotated:
                        if put_back[line] > 0:
                            put_back[line] -= 1
                            continue
                        dated = _ENTRY_DATE.match(line)
                        moved[dated.group(1) if dated else now.strftime("%Y-%m")].append(line)
                    for month in sorted(moved):
                        self._rotate(conn, project_id, month, moved[month], now)
                if note.confirmed_revision != note.current_revision:
                    note = self.store.confirm_in(conn, note)
            decided = self.store.decide_in(
                conn,
                proposal,
                "approved",
                decided_by=meta.actor,
                now=now,
                note="edited and approved" if content is not None else "approved",
            )
            return decided, note

    def reject(
        self,
        project_id: str,
        proposal_id: str,
        meta: WriteMeta,
        *,
        now: datetime,
        reason: str | None,
        code: str | None = None,
    ) -> Proposal:
        """Close a pending held write as rejected with the owner's code and/or reason; the note does not
        change. The reason is screened for secrets first (P24 review r1): Activity shows it to agents."""
        _owner_only(meta, "rejects a held write")
        text = (reason or "").strip() or None
        if text is None and code is None:
            raise MemoryStoreError("memory_reason: a rejection needs a reason")
        if text is not None:
            screen_secrets("reason", text, matchers=self._matchers())
        now = now.astimezone(UTC)
        with self.store.begin() as conn:
            proposal = self._pending_in(conn, project_id, proposal_id)
            return self.store.decide_in(
                conn, proposal, "rejected", decided_by=meta.actor, now=now, note=text, code=code
            )

    def _pending_in(self, conn: Connection, project_id: str, proposal_id: str) -> Proposal:
        proposal = self.store.proposal_in(conn, project_id, proposal_id)
        if proposal.proposal_status != "pending":
            raise MemoryStateError(
                f"memory_state: held write {proposal_id!r} is already {proposal.proposal_status}"
            )
        return proposal

    # --- routed writes: the agent paths (P18.13, ADR-0052) -------------------------------------------------

    def _routed(
        self,
        project_id: str,
        slug: str,
        action: str,
        op: _Op,
        meta: WriteMeta,
        now: datetime,
        *,
        kinds: Sequence[str] = (),
        base_revision: int | None = None,
        reverted_from: int | None = None,
        stored_action: str | None = None,
        distinct_from: Collection[str] = (),
    ) -> Outcome:
        review_every_write = self._review_every_write(project_id)  # read before the write transaction
        with self.store.begin() as conn:
            current = self.store.find_in(conn, project_id, slug)
            held = policy.held(
                policy.REVIEW_POLICY,
                action=action,
                author_kind=meta.author_kind,
                note=current,
                kinds=(*kinds, *((current.kind,) if current is not None else ())),
                review_every_write=review_every_write,
            )
            note, proposal = self._land(
                conn,
                project_id,
                slug,
                op,
                held,
                meta,
                now,
                current=current,
                action=stored_action if stored_action is not None else action,
                base_revision=base_revision,
                reverted_from=reverted_from,
                distinct_from=distinct_from,
            )
            return Outcome(note, proposal)

    def route_create(
        self,
        project_id: str,
        slug: str,
        content: NoteContent,
        meta: WriteMeta,
        *,
        now: datetime,
        distinct_from: Collection[str] = (),
    ) -> Outcome:
        now = now.astimezone(UTC)
        op = self._create_op(project_id, slug, content, meta, now, distinct_from)
        return self._routed(
            project_id,
            slug,
            "create",
            op,
            meta,
            now,
            kinds=(content.kind,),
            distinct_from=tuple(distinct_from),
        )

    def route_update(
        self,
        project_id: str,
        slug: str,
        content: NoteContent,
        *,
        base_revision: int,
        meta: WriteMeta,
        now: datetime,
        verified: bool = False,
    ) -> Outcome:
        now = now.astimezone(UTC)
        op = self._update_op(project_id, slug, content, base_revision, meta, now, verified)
        return self._routed(
            project_id, slug, "update", op, meta, now, kinds=(content.kind,), base_revision=base_revision
        )

    def route_status(
        self, project_id: str, slug: str, action: str, *, base_revision: int, meta: WriteMeta, now: datetime
    ) -> Outcome:
        """``action`` is ``archive`` or ``restore``."""
        now = now.astimezone(UTC)
        op = self._status_op(project_id, slug, action, base_revision, meta, now)
        return self._routed(project_id, slug, action, op, meta, now, base_revision=base_revision)

    def route_revert(
        self,
        project_id: str,
        slug: str,
        *,
        to_revision: int,
        base_revision: int,
        meta: WriteMeta,
        now: datetime,
    ) -> Outcome:
        now = now.astimezone(UTC)
        op = self._revert_op(project_id, slug, to_revision, base_revision, meta, now)
        return self._routed(
            project_id, slug, "revert", op, meta, now, base_revision=base_revision, reverted_from=to_revision
        )

    def route_log(
        self, project_id: str, text: str, refs: Sequence[str], meta: WriteMeta, *, now: datetime
    ) -> Outcome:
        now = now.astimezone(UTC)
        op = self._log_op(project_id, text, refs, meta, now)
        current = self.store.list(project_id, include_archived=True)
        exists = any(n.slug == RUNLOG_SLUG for n in current)
        return self._routed(
            project_id,
            RUNLOG_SLUG,
            "log",
            op,
            meta,
            now,
            base_revision=next((n.current_revision for n in current if n.slug == RUNLOG_SLUG), None),
            stored_action="update" if exists else "create",
        )

    def request_delete(
        self, project_id: str, slug: str, *, base_revision: int, meta: WriteMeta, now: datetime
    ) -> Outcome:
        """Ask the owner to delete an archived note: always a proposal (ADR-0052); nothing is removed here."""
        now = now.astimezone(UTC)
        with self.store.begin() as conn:
            note = self.store.checked_in(conn, project_id, slug, base_revision)
            if note.status != "archived":
                raise MemoryStateError(
                    f"memory_state: note {slug!r} is active; only an archived note can be deleted: archive it"
                    " first"
                )
            if meta.author_kind == "agent":
                budget.check_rate(_agent_writes(conn, project_id, meta.actor, now))
            proposal = self.store.propose_in(
                conn,
                project_id,
                slug,
                _note_content(note),
                action="delete",
                base_revision=base_revision,
                meta=meta,
                now=now,
                status="archived",
            )
            return Outcome(note, proposal)

    def log(self, project_id: str, text: str, refs: Sequence[str], meta: WriteMeta, *, now: datetime) -> Note:
        """Append one entry to the project's runlog, rotating its oldest entries out (P18.08)."""
        now = now.astimezone(UTC)
        return self._apply(self._log_op(project_id, text, refs, meta, now))

    def _log_op(self, project_id: str, text: str, refs: Sequence[str], meta: WriteMeta, now: datetime) -> _Op:
        text = text.strip()
        if not text or not _one_line(text):
            raise budget.MemoryBudgetError(
                "a runlog entry is one line and not empty: what this conversation learned or changed, with"
                " [[links]] to the notes that hold the detail",
                limit=budget.MAX_RUNLOG_ENTRY_BYTES,
                size=budget.size(text),
            )
        for ref in refs:
            if not ref or not _one_line(ref):
                # P18.17: the [[link]] pattern skips line breaks, so a ref holding one would forge an entry
                raise MemoryLinkError(
                    "memory_link: a ref is one note slug, without line breaks or control characters; name"
                    " the notes this entry points to"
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

        def op(conn: Connection) -> Note:
            check_entry(MemoryStore.notes_in(conn, project_id), entry)
            return self._append_entry(conn, project_id, entry, meta, now, matchers)

        return op

    def _append_entry(
        self,
        conn: Connection,
        project_id: str,
        entry: str,
        meta: WriteMeta,
        now: datetime,
        matchers: tuple[Redactor, ...],
        *,
        rated: bool = False,
    ) -> Note:
        """Append one checked entry line to the runlog on ``conn``, rotating its oldest entries out. ``rated``
        counts the write against the agent rate limit even when it is not an ``agent`` write (an agent's
        import)."""
        runlog = self.store.find_in(conn, project_id, RUNLOG_SLUG)
        if runlog is not None and runlog.status != "active":
            raise MemoryStateError("memory_state: the runlog is archived; restore it before logging")
        lines = (runlog.body if runlog is not None else TEMPLATES["runlog"] + "\n").rstrip("\n").split("\n")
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
            rotated = _ROTATED.get()
            if rotated is not None:  # a held write is previewed: its proposal keeps what moved
                rotated.append(line)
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
                guard=self._log_guard(project_id, "create", meta, now, matchers, entry, rated=rated),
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
                guard=self._log_guard(project_id, "update", meta, now, matchers, entry, rated=rated),
            )
        for month in sorted(moved):
            self._rotate(conn, project_id, month, moved[month], now)
        return note

    # --- import (P19.07): many files through the same checks, in one transaction ---------------------------

    def import_notes(
        self,
        project_id: str,
        notes: Sequence[ImportNote],
        entries: Sequence[ImportEntry],
        meta: WriteMeta,
        *,
        now: datetime,
        dry_run: bool,
        agent: bool = False,
    ) -> list[Imported]:
        """Write imported notes and runlog entries, each through the whole pipeline (kinds and links,
        budgets, screening, near-duplicates) inside one ``BEGIN IMMEDIATE`` transaction, each in its own
        savepoint: a refused file changes nothing and the others go on. A note whose links name a note later
        in the set is retried after the others; a slug that exists becomes a new revision on top of the
        current one unless its content is equal (``skip``); runlog entries already in the runlog or a month
        page are skipped, the others appended in date order. ``dry_run`` rolls everything back and reports
        what would happen. ``agent`` routes each write through ``REVIEW_POLICY`` as an agent's would be
        (held writes become proposals); a person's import is never held. ``meta.author_kind`` is
        ``import``: the revisions are unconfirmed."""
        now = now.astimezone(UTC)
        matchers = self._matchers()  # vault records and settings read before the write transaction
        allowed = self._allowed(project_id)
        review_every_write = self._review_every_write(project_id) if agent else False
        results: dict[int, Imported] = {}
        with self.store.begin() as conn:
            work = conn.begin_nested()
            try:
                pending = list(enumerate(notes))
                while pending:
                    retry: list[tuple[int, ImportNote, MemoryStoreError]] = []
                    progress = False
                    for number, item in pending:
                        savepoint = conn.begin_nested()
                        try:
                            done = self._import_note(
                                conn,
                                project_id,
                                item,
                                meta,
                                now,
                                matchers,
                                allowed,
                                agent,
                                review_every_write,
                            )
                        except MemoryLinkError as exc:  # may name a note later in the set: try again
                            savepoint.rollback()
                            retry.append((number, item, exc))
                            continue
                        except MemoryStoreError as exc:
                            savepoint.rollback()
                            results[number] = Imported(item.path, item.slug, None, "refuse", error=exc)
                            continue
                        savepoint.commit()
                        results[number] = done
                        progress = True
                    if not retry:
                        break
                    if progress:
                        pending = [(number, item) for number, item, _exc in retry]
                        continue
                    # no note of the rest landed: they may link each other (a cycle); land them together
                    pending = self._import_cycle(
                        conn,
                        project_id,
                        retry,
                        results,
                        meta,
                        now,
                        matchers,
                        allowed,
                        agent,
                        review_every_write,
                    )
                logged = self._import_entries(
                    conn, project_id, entries, meta, now, matchers, agent, review_every_write
                )
            except BaseException:
                work.rollback()
                raise
            if dry_run:
                work.rollback()
            else:
                work.commit()
        return [results[n] for n in sorted(results)] + logged

    def _import_cycle(
        self,
        conn: Connection,
        project_id: str,
        retry: Sequence[tuple[int, ImportNote, MemoryStoreError]],
        results: dict[int, Imported],
        meta: WriteMeta,
        now: datetime,
        matchers: tuple[Redactor, ...],
        allowed: tuple[str, ...],
        agent: bool,
        review_every_write: bool,
    ) -> list[tuple[int, ImportNote]]:
        """Land notes whose links wait on each other (P19 review r1): each may link the others, then every
        landed note's links must name a note that now exists, and an active note's links an active note (an
        archived one is refused as in a write, P19.13). When one does not, the whole pass is rolled back. A
        refusal that does not depend on the other notes of the pass is final: a link to a note that is
        neither in the project nor in the set, and a link to such a note or to a held one. Those notes are
        refused and every other one goes back to the import loop, because the notes rolled back may have
        taken the room it needed (P19 review r2). A refusal that still stands when the note is tried alone
        after the rollback (a body over its limit) is final too (P19.14). Only when no refusal is final
        are the dangling notes and the pass's refusals refused, as before. The set shrinks every time, so
        the loop ends. Returns the notes to try again."""
        coming = frozenset(item.slug for _number, item, _exc in retry)
        cycle = conn.begin_nested()
        landed: dict[int, Imported] = {}
        refused: dict[int, Imported] = {}
        for number, item, _exc in retry:
            savepoint = conn.begin_nested()
            try:
                done = self._import_note(
                    conn,
                    project_id,
                    item,
                    meta,
                    now,
                    matchers,
                    allowed,
                    agent,
                    review_every_write,
                    coming=coming,
                )
            except MemoryStoreError as exc:
                savepoint.rollback()
                refused[number] = Imported(item.path, item.slug, None, "refuse", error=exc)
                continue
            savepoint.commit()
            landed[number] = done
        status = {n.slug: n.status for n in MemoryStore.notes_in(conn, project_id)}
        dangling: dict[int, str] = {}
        for number, done in landed.items():
            links = done.note.links if done.note is not None and done.proposal is None else ()
            active = done.note is not None and done.note.status == "active"
            # as in a write: an active note links only active notes, an archived one any note (P19.13)
            missing = [
                t
                for t in links
                if t not in GENERATED_PAGES
                and t != done.slug
                and (t not in status or (active and status[t] != "active"))
            ]
            if missing:
                dangling[number] = missing[0]
        if not dangling:
            cycle.commit()
            results.update(landed)
            results.update(refused)
            return []
        cycle.rollback()
        by_number = {number: item for number, item, _exc in retry}
        # a refusal whose cause the rollback may lift (a budget held by a rolled-back note) is not final;
        # one that still stands with the pass rolled back (a body over its limit) is final (P19.14)
        final = {n: done for n, done in refused.items() if isinstance(done.error, MemoryLinkError)}
        for number, done in refused.items():
            if number in final:
                continue
            probe = conn.begin_nested()
            try:
                self._import_note(
                    conn,
                    project_id,
                    by_number[number],
                    meta,
                    now,
                    matchers,
                    allowed,
                    agent,
                    review_every_write,
                    coming=coming,
                )
            except MemoryStoreError as exc:
                final[number] = Imported(done.path, done.slug, None, "refuse", error=exc)
            finally:
                probe.rollback()
        retriable = {by_number[n].slug for n in refused if n not in final}
        final_dangling = {n: t for n, t in dangling.items() if t not in retriable}
        if not final and not final_dangling:  # nothing else to blame: refuse the pass's losers as before
            final, final_dangling = refused, dangling
        for number, target in final_dangling.items():
            item = by_number[number]
            error = MemoryLinkError(
                f"memory_link: [[{target}]] is archived in this project; restore it or link an active note"
                if status.get(target) == "archived"
                else f"memory_link: [[{target}]] names no note in this project; that note was not imported"
            )
            results[number] = Imported(item.path, item.slug, None, "refuse", error=error)
        results.update(final)
        return [(n, item) for n, item in by_number.items() if n not in final_dangling and n not in final]

    def _land(
        self,
        conn: Connection,
        project_id: str,
        slug: str,
        op: _Op,
        held: bool,
        meta: WriteMeta,
        now: datetime,
        *,
        current: Note | None,
        action: str,
        base_revision: int | None = None,
        reverted_from: int | None = None,
        distinct_from: Collection[str] = (),
    ) -> tuple[Note | None, Proposal | None]:
        """Run ``op``; when ``held``, run it in a savepoint that is rolled back and store a proposal. The one
        place every held write (MCP, panel, import) becomes a proposal: it records the runlog entries the
        previewed write rotated out, so approving it moves them to their month pages. ``base_revision``
        defaults to the current note's revision."""
        if not held:
            return op(conn), None
        savepoint = conn.begin_nested()
        try:
            with _recording_rotation() as rotated:
                would_be = op(conn)  # the whole pipeline and the write, then undone
        finally:
            savepoint.rollback()
        if base_revision is None and current is not None:
            base_revision = current.current_revision
        proposal = self.store.propose_in(
            conn,
            project_id,
            slug,
            _note_content(would_be),
            action=action,
            base_revision=base_revision,
            meta=meta,
            now=now,
            reverted_from=reverted_from,
            status=would_be.status,
            distinct_from=distinct_from,
            rotated=rotated,
        )
        return current, proposal

    def _import_note(
        self,
        conn: Connection,
        project_id: str,
        item: ImportNote,
        meta: WriteMeta,
        now: datetime,
        matchers: tuple[Redactor, ...],
        allowed: tuple[str, ...],
        agent: bool,
        review_every_write: bool,
        *,
        coming: Collection[str] = (),
    ) -> Imported:
        slug = item.slug
        existing = self.store.find_in(conn, project_id, slug)
        if existing is not None and _same(existing, item.content):
            return Imported(item.path, slug, None, "skip", note=existing)
        action = "create" if existing is None else "update"
        content = _dated(item.content, meta, existing, now, verified=False)
        status = item.status if existing is None else existing.status

        def guard(c: Connection, values: dict[str, Any]) -> None:
            if values["status"] == "archived":
                _make_archive_room(c, self.store, project_id, slug, budget.size(values["body"]), now)
            notes = MemoryStore.notes_in(c, project_id)
            written = _content(values)
            view = notes if values["status"] == "active" else _as_active(notes)
            check_note(view, slug, written, creating=action == "create", coming=coming)
            budget.check_write(notes, slug, written, status=values["status"], action=action)
            if agent:  # an agent's import is limited like its other writes (P19 review r1)
                budget.check_rate(_agent_writes(c, project_id, meta.actor, now))
            if action == "create" and values["status"] == "active":
                check_duplicate(notes, slug, written, reason=meta.reason)
            screen(written, matchers=matchers, allowed_addresses=allowed)
            check_figures(written)

        def op(c: Connection) -> Note:
            notes = MemoryStore.notes_in(c, project_id)
            view = notes if status == "active" else _as_active(notes)
            checked = check_note(view, slug, content, creating=existing is None, coming=coming)
            if existing is None:
                return self.store.create_in(
                    c, project_id, slug, checked, meta, now=now, status=status, guard=guard
                )
            return self.store.update_in(
                c,
                project_id,
                slug,
                checked,
                base_revision=existing.current_revision,
                meta=meta,
                now=now,
                guard=guard,
            )

        held = agent and policy.held(
            policy.REVIEW_POLICY,
            action=action,
            author_kind="agent",
            note=existing,
            kinds=(content.kind, *((existing.kind,) if existing is not None else ())),
            review_every_write=review_every_write,
        )
        note, proposal = self._land(
            conn, project_id, slug, op, held, meta, now, current=existing, action=action
        )
        return Imported(item.path, slug, None, action, note=note, proposal=proposal)

    def _import_entries(
        self,
        conn: Connection,
        project_id: str,
        entries: Sequence[ImportEntry],
        meta: WriteMeta,
        now: datetime,
        matchers: tuple[Redactor, ...],
        agent: bool,
        review_every_write: bool,
    ) -> list[Imported]:
        known = {
            line
            for n in MemoryStore.notes_in(conn, project_id)
            if n.kind == "runlog"
            for line in n.body.split("\n")
        }
        done: list[Imported] = []
        fresh: list[ImportEntry] = []
        for entry in entries:
            if entry.text in known:
                done.append(Imported(entry.path, RUNLOG_SLUG, entry.line, "skip"))
                continue
            known.add(entry.text)
            fresh.append(entry)
        for entry in sorted(fresh, key=lambda e: e.text[2:12]):  # date order, stable within a day
            savepoint = conn.begin_nested()
            try:
                entry_size = budget.size(entry.text)
                if entry_size > budget.MAX_RUNLOG_ENTRY_BYTES:
                    raise budget.MemoryBudgetError(
                        f"the runlog entry would be {entry_size:,} B; an entry is at most"
                        f" {budget.MAX_RUNLOG_ENTRY_BYTES:,} B: shorten it and link notes",
                        limit=budget.MAX_RUNLOG_ENTRY_BYTES,
                        size=entry_size,
                    )
                runlog = self.store.find_in(conn, project_id, RUNLOG_SLUG)
                text = entry.text

                def op(c: Connection, text: str = text) -> Note:
                    check_entry(_as_active(MemoryStore.notes_in(c, project_id)), text)
                    return self._append_entry(c, project_id, text, meta, now, matchers, rated=agent)

                held = agent and policy.held(
                    policy.REVIEW_POLICY,
                    action="log",
                    author_kind="agent",
                    note=runlog,
                    kinds=("runlog",),
                    review_every_write=review_every_write,
                )
                note, proposal = self._land(
                    conn,
                    project_id,
                    RUNLOG_SLUG,
                    op,
                    held,
                    meta,
                    now,
                    current=runlog,
                    action="update" if runlog is not None else "create",
                )
            except MemoryStoreError as exc:
                savepoint.rollback()
                done.append(Imported(entry.path, RUNLOG_SLUG, entry.line, "refuse", error=exc))
                continue
            savepoint.commit()
            done.append(Imported(entry.path, RUNLOG_SLUG, entry.line, "append", note=note, proposal=proposal))
        return sorted(done, key=lambda d: (d.path, d.line or 0))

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
        """Budgets only, no screening: only ``_append_entry`` moves lines to a month page, and every line it
        can move is an entry that passed ``_log_guard`` (which screens the entry on its own, P19.16) or a
        line of a runlog body that passed ``_guard`` or ``_log_guard`` when it was written."""

        def guard(conn: Connection, values: dict[str, Any]) -> None:
            content = _content(values)
            _make_archive_room(conn, self.store, project_id, slug, budget.size(content.body), now)
            notes = MemoryStore.notes_in(conn, project_id)
            budget.check_write(notes, slug, content, status="archived", action=action)

        return guard

    def _log_guard(
        self,
        project_id: str,
        action: str,
        meta: WriteMeta,
        now: datetime,
        matchers: tuple[Redactor, ...],
        entry: str,
        *,
        rated: bool = False,
    ) -> Guard:
        allowed = self._allowed(project_id)

        def guard(conn: Connection, values: dict[str, Any]) -> None:
            notes = MemoryStore.notes_in(conn, project_id)
            content = _content(values)
            budget.check_write(notes, RUNLOG_SLUG, content, status="active", action=action)
            if meta.author_kind == "agent" or rated:
                budget.check_rate(_agent_writes(conn, project_id, meta.actor, now))
            screen(content, matchers=matchers, allowed_addresses=allowed)
            # The new entry on its own as well (P19.16): when the byte cap rotates the entry itself out it
            # is in no screened body, yet it lands on its month page or in a held proposal's ``rotated``.
            findings = find(
                replace(content, title="", summary="", body=entry),
                matchers=matchers,
                allowed_addresses=allowed,
            )
            if findings:
                raise MemoryScreenError([Finding("entry", 1, f.rule) for f in findings])
            # Only the new entry: entries logged before the figure check (P18.07) stay and must not block
            # every later append (P18 review r1).
            check_figures(replace(content, body=entry))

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
        rated: bool = True,
    ) -> Guard:
        """``rated=False`` skips the agent write rate: the owner's approval of a held write, which was counted
        when it was held (P19.04)."""
        matchers = () if action == "archive" else self._matchers()  # vault records opened outside the write
        allowed = self._allowed(project_id)

        def guard(conn: Connection, values: dict[str, Any]) -> None:
            if values["status"] == "archived":
                _make_archive_room(conn, self.store, project_id, slug, budget.size(values["body"]), now)
            notes = MemoryStore.notes_in(conn, project_id)
            content = _content(values)
            if action != "archive":
                # an archived note may link archived notes (P19.13); only a created one is archived here
                view = notes if values["status"] == "active" or action != "create" else _as_active(notes)
                check_note(view, slug, content, creating=action == "create")
            budget.check_write(notes, slug, content, status=values["status"], action=action)
            if meta.author_kind == "agent" and rated:
                budget.check_rate(_agent_writes(conn, project_id, meta.actor, now))
            if action == "create" and values["status"] == "active":
                check_duplicate(notes, slug, content, distinct_from=distinct_from, reason=meta.reason)
            if action != "archive":
                screen(content, matchers=matchers, allowed_addresses=allowed)
                check_figures(content)

        return guard
