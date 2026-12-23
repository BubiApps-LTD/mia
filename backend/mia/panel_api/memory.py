# SPDX-License-Identifier: AGPL-3.0-only

"""Project memory in the panel (P18.16, docs/panel/panel.md#memory): every note operation the memory tools do,
on the same ``MemoryService`` and with the same refusals. Every route needs a session, and CSRF on the
state-changing ones (``require_session``).

- ``GET /api/projects/{id}/memory``: the brief, the index of active notes, the archived notes and the usage.
- ``GET /api/projects/{id}/memory/notes/{slug}``: one note; ``follow_links=1`` adds the active notes it links.
- ``GET /api/projects/{id}/memory/search``: full-text search (words are data, never FTS syntax).
- ``GET /api/projects/{id}/memory/notes/{slug}/revisions``: the revisions, newest first, each with its diff.
- ``PUT /api/projects/{id}/memory/notes/{slug}``: create, or replace whole with ``base_revision``.
- ``POST /api/projects/{id}/memory/notes/{slug}/edit``: replace text that occurs exactly once.
- ``POST /api/projects/{id}/memory/runlog``: append one runlog entry.
- ``POST /api/projects/{id}/memory/notes/{slug}/archive`` | ``/restore`` | ``/revert``.
- ``DELETE /api/projects/{id}/memory/notes/{slug}?base_revision=N``: delete an archived note; the owner's
  delete is applied at once, it is the approval (an agent's ``memory_delete`` only asks, ADR-0052).
- ``GET|PATCH /api/projects/{id}/memory/settings`` (P19.05): memory on or off and the allow-listed support
  e-mail, with the limits read-only (``memory_settings_get`` / ``memory_settings_set``); ``PUT
  /api/projects/{id}/memory/settings/review``: **Review every agent write**, panel-only (``approval``,
  ADR-0052). With memory off the memory tools answer ``memory_disabled``; the panel keeps working.
- ``GET /api/projects/{id}/memory/export`` (P19.06): the memory as an Obsidian vault in a deterministic zip
  (``mia.memory.export``, the same files as ``memory_export`` and ``mia memory export``).
- ``POST /api/projects/{id}/memory/import?dry_run=true|false`` (P19.07): a zip of Markdown files (body
  ``application/zip``, at most 2 MB and 200 files) through ``mia.memory.importer`` (the same import as
  ``memory_import``); the report lists accepted, refused (rule and line), skipped and renamed files. The
  owner's import writes unconfirmed ``import`` revisions and is never held.
- ``POST /api/projects/{id}/memory/notes/{slug}/confirm`` (P19.04): the owner confirms the current revision
  (``base_revision``); no revision is written.
- ``GET /api/projects/{id}/memory/proposals``: the pending held writes, each with its diff against the note as
  it is now and ``conflict`` when the note moved since; ``POST .../proposals/{proposal_id}/approve`` (optional
  ``note``: "Edit and approve" a held create or update) and ``.../reject`` (a reason). Confirm, the queue and
  the decisions are panel-only (``approval``, ADR-0052): agents never read a pending proposal.

A write is authored ``owner`` with the panel session ID as actor and is born confirmed (the store sets
``confirmed_revision``); it is never held for review. A refusal answers ``{"detail": {"code", "message"}}``
with the pipeline's code (``memory_budget``, ``memory_screen``, ``memory_conflict``, ``memory_duplicate``,
...): 404 for ``memory_not_found``, 409 for a conflict, an existing slug or a wrong state, else 422. The
panel gets the raw Markdown (its renderer sanitizes it); agents get it escaped from the memory tools. An
unknown project is 404 (U-09).
"""

import difflib
import re
from collections.abc import Callable
from datetime import UTC, date, datetime
from typing import Annotated, Final, Literal

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request, Response, status
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import Engine

from mia.actions.catalog import REJECT_CODE_OTHER, RejectCode
from mia.mcp.memory_tools import RULES_URI, Kind, matching_line, revision_diff
from mia.mcp.resources import load_memory_rules
from mia.memory import settings as memory_settings
from mia.memory.budget import MAX_ACTIVE_BODY_BYTES, MAX_ACTIVE_NOTES, plain_limit_rows, size
from mia.memory.export import vault, vault_file_name, vault_zip
from mia.memory.freshness import is_stale, review_by, superseded_by
from mia.memory.importer import MAX_ZIP_BYTES, MemoryImportError, files_from_zip, import_files
from mia.memory.index import entries, note_flags, render_brief
from mia.memory.kinds import GENERATED_PAGES, backlinks
from mia.memory.service import MemoryService
from mia.memory.store import (
    MemoryConflictError,
    MemoryExistsError,
    MemoryNotFoundError,
    MemoryStateError,
    MemoryStore,
    MemoryStoreError,
    Note,
    NoteContent,
    Proposal,
    WriteMeta,
)
from mia.panel_api.auth import require_session
from mia.panel_api.connections import panel_now, state_engine, vault_of
from mia.panel_api.security import PanelSession
from mia.state.projects import ProjectStore

__all__ = ["router"]

SEARCH_LIMIT: Final = 200
_WORD: Final = re.compile(r"\w+")


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class MemoryUsage(_Body):
    notes: int
    note_limit: int
    bytes_used: int
    """Active body bytes of the project's memory."""
    bytes_limit: int
    pending_review: int
    """Notes with an agent write waiting for the owner."""
    to_review: int
    """The review queue (P19.04): held writes, plus active notes unconfirmed, changed since confirmed or
    stale."""


class MemoryIndexNote(_Body):
    slug: str
    kind: str
    status: Literal["active", "archived"]
    title: str
    summary: str
    updated: str
    """Day of the last write, YYYY-MM-DD (UTC)."""
    flags: list[str]
    """unconfirmed, changed since confirmed, stale, superseded by [[x]], pending review."""
    body_bytes: int
    author_kind: str
    """agent, owner, import or system: who wrote the current revision (the Memory tab's author mark)."""
    client_name: str | None
    """The agent's self-reported client name, escaped by the panel; null for a person."""
    revision: int
    """The note's current revision (the base of a confirm, P19.04)."""
    confirmed_revision: int | None
    """The revision a person confirmed, or null."""


class MemoryOverview(_Body):
    provenance: str
    project_id: str
    brief: str
    """The brief agents get at conversation start (header, overview, index lines, last runlog entries)."""
    notes: list[MemoryIndexNote]
    """The active notes in index order (hubs, topics, runlog)."""
    archived: list[MemoryIndexNote]
    """The archived notes and runlog months, in slug order."""
    usage: MemoryUsage


class MemoryNoteView(_Body):
    slug: str
    kind: str
    status: Literal["active", "archived"]
    title: str
    summary: str
    body: str
    """The raw Markdown body (the panel's renderer sanitizes it)."""
    links: list[str]
    backlinks: list[str]
    """Active notes linking here."""
    as_of: str | None
    supersedes: str | None
    verified_at: str | None
    review_by: str | None
    revision: int
    confirmed_revision: int | None
    confirmed: bool
    """A person confirmed the current revision."""
    updated_at: str
    created_at: str
    """When the note was created; a note deleted and created again under the slug has another one, so a
    write names it as ``base_created_at`` to write on the very note it read."""
    author_kind: str
    """agent, owner, import or system: who wrote the current revision."""
    client_name: str | None
    stale: bool
    flags: list[str]
    linked_from: str | None
    """Null when asked by slug; else the note that links here (``follow_links``)."""


class MemoryNotes(_Body):
    provenance: str
    project_id: str
    notes: list[MemoryNoteView]


class MemorySearchHit(_Body):
    slug: str
    kind: str
    status: Literal["active", "archived"]
    title: str
    summary: str
    updated: str
    line: str
    """The first line that holds a word of the query."""


class MemorySearch(_Body):
    provenance: str
    project_id: str
    query: str
    hits: list[MemorySearchHit]
    """Best match first (full-text rank)."""


class MemoryRevisionView(_Body):
    revision: int
    action: str
    created_at: str
    author_kind: str
    actor: str | None
    """Token ID, OAuth client or panel session that wrote it."""
    client_name: str | None
    reason: str | None
    sources: list[str]
    reverted_from: int | None
    status: str
    title: str
    summary: str
    body: str
    diff: str
    """Unified diff from the revision before (title, summary, status, body)."""


class MemoryHistory(_Body):
    provenance: str
    project_id: str
    slug: str
    current_revision: int
    revisions: list[MemoryRevisionView]
    """Newest first."""


class MemoryWritten(_Body):
    provenance: str
    project_id: str
    action: Literal["create", "update", "archive", "restore", "revert", "confirm"]
    note: MemoryNoteView


class MemoryNoteWrite(_Body):
    kind: Kind
    title: str = Field(min_length=1, max_length=200)
    summary: str = Field(min_length=1, max_length=300)
    body: str = Field(max_length=20_000)
    base_revision: int | None = Field(default=None, ge=1)
    """Absent to create; the current revision to replace the note whole."""
    base_created_at: str | None = Field(default=None, max_length=64)
    """The ``created_at`` of the note read; another note under the slug (deleted and created again) is
    ``memory_conflict`` even at the same revision."""
    reason: str | None = Field(default=None, max_length=500)
    sources: list[str] = Field(default_factory=list, max_length=20)
    as_of: str | None = Field(default=None, max_length=10)
    supersedes: str | None = Field(default=None, max_length=64)
    distinct_from: list[str] = Field(default_factory=list, max_length=5)
    """Near-duplicate notes this one differs from; needs a reason."""


class MemoryNoteEdit(_Body):
    old_text: str = Field(min_length=1, max_length=20_000)
    new_text: str = Field(max_length=20_000)
    base_revision: int = Field(ge=1)
    reason: str | None = Field(default=None, max_length=500)
    verified: bool = False


class MemoryRunlogEntry(_Body):
    text: str = Field(min_length=1, max_length=300)
    refs: list[str] = Field(default_factory=list, max_length=5)


class MemoryStatusChange(_Body):
    base_revision: int = Field(ge=1)
    base_created_at: str | None = Field(default=None, max_length=64)
    """As on ``MemoryNoteWrite``: the ``created_at`` of the note read."""
    reason: str | None = Field(default=None, max_length=500)


class MemoryRevert(_Body):
    revision: int = Field(ge=1)
    base_revision: int = Field(ge=1)
    reason: str | None = Field(default=None, max_length=500)


class MemoryLimitRow(_Body):
    limit: str
    value: str


class MemorySettingsView(_Body):
    provenance: str
    project_id: str
    enabled: bool
    """Memory on; off: the memory tools answer ``memory_disabled`` and the brief leaves project_overview."""
    support_email: str | None
    """The one support address notes may hold (lower case)."""
    review_every_write: bool
    """Every agent write waits for the owner's review (panel-only)."""
    limits: list[MemoryLimitRow]
    """The limits MIA refuses writes at, read-only."""
    rules: str
    """The rules page agents read (its MCP resource URI)."""
    rules_page: str
    """That page's Markdown (packaged with MIA, the same for every project)."""


class MemorySettingsPatch(_Body):
    enabled: bool | None = None
    """Absent: unchanged."""
    support_email: str | None = Field(default=None, max_length=memory_settings.MAX_EMAIL_BYTES)
    """Absent: unchanged; null or empty: cleared."""


class MemoryReviewSetting(_Body):
    review_every_write: bool


class MemoryConfirm(_Body):
    base_revision: int = Field(ge=1)
    """The revision the owner read and confirms."""


class MemoryProposalView(_Body):
    proposal_id: str
    slug: str
    action: Literal["create", "update", "archive", "restore", "revert", "delete"]
    kind: str
    title: str
    summary: str
    body: str
    """The note as the held write would leave it (raw Markdown; the panel's renderer sanitizes it)."""
    status: Literal["active", "archived"]
    base_revision: int | None
    """The revision the agent wrote against; null for a held create."""
    reverted_from: int | None
    current_revision: int | None
    """The note's revision now; null when the note does not exist (yet, or any more)."""
    conflict: bool
    """The note moved since the write was held: approving it is refused as ``memory_conflict``."""
    as_of: str | None
    """The fact date the held write would leave on the note."""
    supersedes: str | None
    """The note the held write would mark as superseded."""
    current_as_of: str | None
    """The note's fact date now; null when it has none or the note does not exist."""
    current_supersedes: str | None
    """The note the note supersedes now; null when none or the note does not exist."""
    verified_at: str | None
    """The verification date approving the held write leaves on the note (P19.24); null for a held create
    (its approval verifies the note on the day it is approved) and a held delete."""
    review_by: str | None
    """The review deadline approving the held write leaves on the note; null as ``verified_at``."""
    current_verified_at: str | None
    """The note's verification date now; null when it has none or the note does not exist."""
    current_review_by: str | None
    """The note's review deadline now; null when it has none or the note does not exist."""
    owner_verified_at: str | None
    """The verification date "Edit and approve" leaves on the note (P19.26): the owner's own revision is
    verified on the day it is saved, today on the panel's clock; null for a held create (it has no note
    yet), delete, archive, restore or revert."""
    owner_review_by: str | None
    """The review deadline "Edit and approve" leaves on the note, calculated from ``owner_verified_at``;
    null as ``owner_verified_at``."""
    diff: str
    """Unified diff from the note as it is now to the held write (title, summary, status, as_of,
    supersedes, and for an existing note verified_at and review_by, body); empty when the held write changes
    none of them."""
    author_kind: str
    actor: str | None
    client_name: str | None
    reason: str | None
    sources: list[str]
    created_at: str
    proposal_status: Literal["pending", "approved", "rejected"]
    decided_at: str | None
    decision_note: str | None
    decision_code: str | None = None
    """A rejection's code (P24 review r1); null for an approval or a rejection without one."""


class MemoryProposals(_Body):
    provenance: str
    project_id: str
    proposals: list[MemoryProposalView]
    """Oldest first."""


class MemoryApprovalEdit(_Body):
    title: str = Field(min_length=1, max_length=200)
    summary: str = Field(min_length=1, max_length=300)
    body: str = Field(max_length=20_000)
    as_of: str | None = Field(default=None, max_length=10)
    supersedes: str | None = Field(default=None, max_length=64)
    """``as_of`` and ``supersedes`` left out keep the held write's values; set (null included), they replace
    them (P19.19)."""


class MemoryApproval(_Body):
    note: MemoryApprovalEdit | None = None
    """Absent: approve the held write as it is; set: "Edit and approve" (a held create or update only)."""


class MemoryRejection(_Body):
    code: RejectCode | None = None
    """Why, as one of the reject codes the Approvals inbox offers (P24 review r1), apart from the note."""
    reason: str | None = Field(default=None, max_length=500)
    """The owner's note; needed without a code and with ``other``. Screened for secrets before it is kept."""

    @model_validator(mode="after")
    def _other_needs_text(self) -> "MemoryRejection":
        if self.code == REJECT_CODE_OTHER and not (self.reason or "").strip():
            raise ValueError("a rejection with the code other needs a text")
        return self


class MemoryDecision(_Body):
    provenance: str
    project_id: str
    proposal: MemoryProposalView
    note: MemoryNoteView | None
    """The note after the decision; null when an approved delete removed it or a rejected create never was."""


# --- helpers ---------------------------------------------------------------------------------------------


def _refused(exc: MemoryStoreError) -> HTTPException:
    if isinstance(exc, MemoryNotFoundError):
        code = status.HTTP_404_NOT_FOUND
    elif isinstance(exc, MemoryConflictError | MemoryExistsError | MemoryStateError):
        code = status.HTTP_409_CONFLICT
    else:
        code = status.HTTP_422_UNPROCESSABLE_CONTENT
    return HTTPException(code, {"code": exc.code, "message": str(exc)})


def _run[T](fn: Callable[[], T]) -> T:
    try:
        return fn()
    except MemoryStoreError as exc:
        raise _refused(exc) from None


def _project(request: Request, project_id: str) -> tuple[Engine, str]:
    """The state engine and the project's name; an unknown project is 404 (U-09)."""
    engine = state_engine(request)
    found = ProjectStore(engine).snapshot().project(project_id)
    if found is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"no project {project_id!r}")
    return engine, found.name


def _service(request: Request, engine: Engine) -> MemoryService:
    return MemoryService(engine, vault=vault_of(request))


def _owner(session: PanelSession, reason: str | None, sources: list[str] | None = None) -> WriteMeta:
    return WriteMeta(
        author_kind="owner",
        actor=session.session_id,
        reason=(reason or "").strip() or None,
        sources=tuple(sources or ()),
    )


def _at(request: Request) -> tuple[str, datetime]:
    now = panel_now(request).astimezone(UTC)
    return now.strftime("%Y-%m-%dT%H:%M:%SZ"), now


def _state(note: Note) -> Literal["active", "archived"]:
    return "archived" if note.status == "archived" else "active"


def _view(
    store: MemoryStore, notes: list[Note], note: Note, now: datetime, linked_from: str | None = None
) -> MemoryNoteView:
    today = now.date()
    pending = {p.slug for p in store.pending_proposals(note.project_id)}
    author_kind, client_name = _author(store, note.project_id, note.slug)
    return MemoryNoteView(
        slug=note.slug,
        kind=note.kind,
        status=_state(note),
        title=note.title,
        summary=note.summary,
        body=note.body,
        links=list(note.links),
        backlinks=list(backlinks(notes, note.slug)),
        as_of=note.as_of,
        supersedes=note.supersedes,
        verified_at=note.verified_at,
        review_by=note.review_by,
        revision=note.current_revision,
        confirmed_revision=note.confirmed_revision,
        confirmed=note.confirmed_revision is not None and note.confirmed_revision == note.current_revision,
        updated_at=note.updated_at,
        created_at=note.created_at,
        author_kind=author_kind,
        client_name=client_name,
        stale=is_stale(note, today=today),
        flags=list(note_flags(note, marks=superseded_by(notes), pending=pending, today=today)),
        linked_from=linked_from,
    )


def _author(store: MemoryStore, project_id: str, slug: str) -> tuple[str, str | None]:
    """Who wrote the note's current revision: ``(author_kind, client_name)``."""
    last = next(iter(store.history(project_id, slug, limit=1)), None)
    return (last.author_kind, last.client_name) if last is not None else ("system", None)


def _written(request: Request, engine: Engine, project_id: str, action: str, note: Note) -> MemoryWritten:
    at, now = _at(request)
    store = MemoryStore(engine)
    notes = store.list(project_id, include_archived=True)
    return MemoryWritten(
        provenance=(
            f"provenance: project memory of {project_id}, {action} of note {note.slug} written by the owner"
            f" in the panel at {at} as revision r{note.current_revision}, confirmed"
        ),
        project_id=project_id,
        action=action,  # type: ignore[arg-type]
        note=_view(store, notes, note, now),
    )


def _lines(item: Note | Proposal, dates: tuple[str | None, str | None] | None = None) -> list[str]:
    # as_of and supersedes are part of the diff, so a change of only one of them is shown (P19.20); so are
    # the verification date and review deadline an approval leaves on an existing note (P19.24)
    verified = (
        [] if dates is None else [f"verified_at: {dates[0] or 'none'}", f"review_by: {dates[1] or 'none'}"]
    )
    return [
        f"title: {item.title}",
        f"summary: {item.summary}",
        f"status: {item.status}",
        f"as_of: {item.as_of or 'none'}",
        f"supersedes: {item.supersedes or 'none'}",
        *verified,
        "",
        *item.body.split("\n"),
    ]


def _applied_dates(proposal: Proposal, note: Note | None) -> tuple[str | None, str | None]:
    """The verification date and review deadline approving ``proposal`` leaves on the existing ``note``: a
    held write stores the note as it would leave it, dates included (P19.17); a proposal stored without
    them keeps the note's own, as its approval does."""
    if note is None or proposal.action in ("create", "delete"):
        return None, None
    if proposal.verified_at is None:
        return note.verified_at, note.review_by
    return proposal.verified_at, proposal.review_by


def _owner_dates(proposal: Proposal, note: Note | None, today: date) -> tuple[str | None, str | None]:
    """The verification date and review deadline "Edit and approve" leaves on the existing ``note``: the
    owner's revision is verified on the day it is saved (``MemoryService`` dates a person's write today)."""
    if note is None or proposal.action != "update":
        return None, None
    return today.isoformat(), review_by(proposal.kind, today).isoformat()


def _proposal_view(proposal: Proposal, note: Note | None, now: datetime) -> MemoryProposalView:
    applied_verified_at, applied_review_by = _applied_dates(proposal, note)
    owner_verified_at, owner_review_by = _owner_dates(proposal, note, now.date())
    before = [] if note is None else _lines(note, (note.verified_at, note.review_by))
    after = (
        []
        if proposal.action == "delete"
        else _lines(proposal, None if note is None else (applied_verified_at, applied_review_by))
    )
    current = None if note is None else note.current_revision
    return MemoryProposalView(
        proposal_id=proposal.proposal_id,
        slug=proposal.slug,
        action=proposal.action,  # type: ignore[arg-type]
        kind=proposal.kind,
        title=proposal.title,
        summary=proposal.summary,
        body=proposal.body,
        status="archived" if proposal.status == "archived" else "active",
        base_revision=proposal.base_revision,
        reverted_from=proposal.reverted_from,
        current_revision=current,
        conflict=current != proposal.base_revision,
        as_of=proposal.as_of,
        supersedes=proposal.supersedes,
        current_as_of=None if note is None else note.as_of,
        current_supersedes=None if note is None else note.supersedes,
        verified_at=applied_verified_at,
        review_by=applied_review_by,
        current_verified_at=None if note is None else note.verified_at,
        current_review_by=None if note is None else note.review_by,
        owner_verified_at=owner_verified_at,
        owner_review_by=owner_review_by,
        diff="\n".join(
            difflib.unified_diff(
                before,
                after,
                fromfile="empty" if current is None else f"r{current}",
                tofile="held write",
                lineterm="",
            )
        ),
        author_kind=proposal.author_kind,
        actor=proposal.actor,
        client_name=proposal.client_name,
        reason=proposal.reason,
        sources=list(proposal.sources),
        created_at=proposal.created_at,
        proposal_status=proposal.proposal_status,  # type: ignore[arg-type]
        decided_at=proposal.decided_at,
        decision_note=proposal.decision_note,
        decision_code=proposal.decision_code,
    )


# --- routes ----------------------------------------------------------------------------------------------

router = APIRouter(tags=["memory"], dependencies=[Depends(require_session)])

ProjectId = Annotated[str, Path(min_length=1, max_length=64)]
Slug = Annotated[str, Path(min_length=1, max_length=64)]
Session = Annotated[PanelSession, Depends(require_session)]
_PREFIX: Final = "/projects/{project_id}/memory"


@router.get(_PREFIX, operation_id="getProjectMemory")
async def get_project_memory(project_id: ProjectId, request: Request) -> MemoryOverview:
    """The brief, the index of active notes, the archived notes and the usage against the limits."""
    engine, name = _project(request, project_id)
    at, now = _at(request)
    store = MemoryStore(engine)
    every = store.list(project_id, include_archived=True)
    active = [n for n in every if n.status == "active"]
    held = store.pending_proposals(project_id)
    pending = {p.slug for p in held}
    marks = superseded_by(every)
    authors = {n.slug: _author(store, project_id, n.slug) for n in every}
    by_slug = {n.slug: n for n in every}
    listed = [
        MemoryIndexNote(
            slug=e.slug,
            kind=e.kind,
            status="active",
            title=e.title,
            summary=e.summary,
            updated=e.updated,
            flags=list(e.flags),
            body_bytes=e.body_bytes,
            author_kind=authors[e.slug][0],
            client_name=authors[e.slug][1],
            revision=by_slug[e.slug].current_revision,
            confirmed_revision=by_slug[e.slug].confirmed_revision,
        )
        for e in entries(active, pending=pending, today=now.date())
    ]
    archived = [
        MemoryIndexNote(
            slug=n.slug,
            kind=n.kind,
            status="archived",
            title=n.title,
            summary=n.summary,
            updated=n.updated_at[:10],
            flags=list(note_flags(n, marks=marks, pending=pending, today=now.date())),
            body_bytes=size(n.body),
            author_kind=authors[n.slug][0],
            client_name=authors[n.slug][1],
            revision=n.current_revision,
            confirmed_revision=n.confirmed_revision,
        )
        for n in every
        if n.status == "archived"
    ]
    attention = {"unconfirmed", "changed since confirmed", "stale"}
    used = sum(size(n.body) for n in active)
    return MemoryOverview(
        provenance=(
            f"provenance: project memory of {project_id}: {len(active)} active notes, {used:,} of"
            f" {MAX_ACTIVE_BODY_BYTES:,} B, index generated by MIA at {at} from the stored notes"
        ),
        project_id=project_id,
        brief=render_brief(name, active, pending=pending, today=now.date()),
        notes=listed,
        archived=archived,
        usage=MemoryUsage(
            notes=len(active),
            note_limit=MAX_ACTIVE_NOTES,
            bytes_used=used,
            bytes_limit=MAX_ACTIVE_BODY_BYTES,
            pending_review=len(pending),
            to_review=len(held) + sum(1 for n in listed if attention.intersection(n.flags)),
        ),
    )


@router.get(f"{_PREFIX}/notes/{{slug}}", operation_id="getMemoryNote")
async def get_memory_note(
    project_id: ProjectId,
    slug: Slug,
    request: Request,
    follow_links: Annotated[int, Query(ge=0, le=1, description="1: also the active notes it links.")] = 0,
) -> MemoryNotes:
    """One note with its provenance; ``follow_links=1`` adds the active notes it links, one level deep."""
    engine, _name = _project(request, project_id)
    at, now = _at(request)
    store = MemoryStore(engine)
    notes = store.list(project_id, include_archived=True)
    by_slug = {n.slug: n for n in notes}
    note = by_slug.get(slug)
    if note is None:  # another project's slug answers like a missing one (U-09)
        raise _refused(MemoryNotFoundError(f"memory_not_found: no note {slug!r} in project {project_id}"))
    served = [_view(store, notes, note, now)]
    if follow_links:
        for target in note.links:
            linked = by_slug.get(target)
            if target == slug or target in GENERATED_PAGES or linked is None or linked.status != "active":
                continue
            served.append(_view(store, notes, linked, now, linked_from=slug))
    return MemoryNotes(
        provenance=(
            f"provenance: project memory of {project_id}, note {slug} r{note.current_revision} updated"
            f" {note.updated_at[:10]}, read by MIA at {at}"
        ),
        project_id=project_id,
        notes=served,
    )


@router.get(f"{_PREFIX}/search", operation_id="searchProjectMemory")
async def search_project_memory(
    project_id: ProjectId,
    request: Request,
    q: Annotated[str, Query(min_length=1, max_length=200, description="Words to find (all of them).")],
    include_archived: bool = False,
) -> MemorySearch:
    """Full-text search over title, summary and body; the query's words are matched as plain words."""
    engine, _name = _project(request, project_id)
    at, _now = _at(request)
    words = _WORD.findall(q)
    if not words:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "the query needs at least one word")
    found = MemoryStore(engine).search(project_id, q, include_archived=include_archived, limit=SEARCH_LIMIT)
    return MemorySearch(
        provenance=(
            f"provenance: full-text search of the project memory of {project_id}"
            f" ({'archived included' if include_archived else 'active notes'}), {len(found)} notes,"
            f" run by MIA at {at}"
        ),
        project_id=project_id,
        query=q,
        hits=[
            MemorySearchHit(
                slug=n.slug,
                kind=n.kind,
                status=_state(n),
                title=n.title,
                summary=n.summary,
                updated=n.updated_at[:10],
                line=matching_line(n, words),
            )
            for n in found
        ],
    )


@router.get(f"{_PREFIX}/notes/{{slug}}/revisions", operation_id="listMemoryRevisions")
async def list_memory_revisions(project_id: ProjectId, slug: Slug, request: Request) -> MemoryHistory:
    """Every kept revision of the note, newest first, each with its diff from the revision before."""
    engine, _name = _project(request, project_id)
    at, _now = _at(request)
    store = MemoryStore(engine)
    revisions = _run(lambda: store.history(project_id, slug))
    by_number = {r.revision: r for r in revisions}
    return MemoryHistory(
        provenance=(
            f"provenance: revision history of note {slug} in the project memory of {project_id},"
            f" {len(revisions)} revisions kept, read by MIA at {at}"
        ),
        project_id=project_id,
        slug=slug,
        current_revision=revisions[0].revision if revisions else 0,
        revisions=[
            MemoryRevisionView(
                revision=r.revision,
                action=r.action,
                created_at=r.created_at,
                author_kind=r.author_kind,
                actor=r.actor,
                client_name=r.client_name,
                reason=r.reason,
                sources=list(r.sources),
                reverted_from=r.reverted_from,
                status=r.status,
                title=r.title,
                summary=r.summary,
                body=r.body,
                diff=revision_diff(by_number.get(r.revision - 1), r),
            )
            for r in revisions
        ],
    )


@router.put(f"{_PREFIX}/notes/{{slug}}", operation_id="putMemoryNote")
async def put_memory_note(
    project_id: ProjectId, slug: Slug, body: MemoryNoteWrite, request: Request, session: Session
) -> MemoryWritten:
    """Create the note, or replace it whole when ``base_revision`` names its current revision."""
    engine, _name = _project(request, project_id)
    service = _service(request, engine)
    meta = _owner(session, body.reason, body.sources)
    _at_text, now = _at(request)
    content = NoteContent(
        kind=body.kind,
        title=body.title,
        summary=body.summary,
        body=body.body,
        as_of=body.as_of,
        supersedes=body.supersedes,
    )
    if body.base_revision is None:
        note = _run(
            lambda: service.create(project_id, slug, content, meta, now=now, distinct_from=body.distinct_from)
        )
        return _written(request, engine, project_id, "create", note)
    base, created = body.base_revision, body.base_created_at
    note = _run(
        lambda: service.update(
            project_id, slug, content, base_revision=base, meta=meta, now=now, base_created_at=created
        )
    )
    return _written(request, engine, project_id, "update", note)


@router.post(f"{_PREFIX}/notes/{{slug}}/edit", operation_id="editMemoryNote")
async def edit_memory_note(
    project_id: ProjectId, slug: Slug, body: MemoryNoteEdit, request: Request, session: Session
) -> MemoryWritten:
    """Replace ``old_text``, which must occur exactly once in the body, with ``new_text``."""
    engine, _name = _project(request, project_id)
    service = _service(request, engine)
    meta = _owner(session, body.reason)
    _at_text, now = _at(request)

    def edit() -> Note:
        content = service.edited(
            project_id, slug, body.old_text, body.new_text, base_revision=body.base_revision
        )
        return service.update(
            project_id,
            slug,
            content,
            base_revision=body.base_revision,
            meta=meta,
            now=now,
            verified=body.verified,
        )

    return _written(request, engine, project_id, "update", _run(edit))


@router.post(f"{_PREFIX}/runlog", operation_id="appendMemoryRunlog")
async def append_memory_runlog(
    project_id: ProjectId, body: MemoryRunlogEntry, request: Request, session: Session
) -> MemoryWritten:
    """Append one dated entry to the project's runlog; its oldest entries move to the archived month pages."""
    engine, _name = _project(request, project_id)
    service = _service(request, engine)
    meta = _owner(session, None)
    _at_text, now = _at(request)
    existed = any(n.slug == "runlog" for n in service.store.list(project_id, include_archived=True))
    refs = list(dict.fromkeys(body.refs))
    note = _run(lambda: service.log(project_id, body.text, refs, meta, now=now))
    return _written(request, engine, project_id, "update" if existed else "create", note)


def _set_status(
    action: Literal["archive", "restore"],
    project_id: str,
    slug: str,
    body: MemoryStatusChange,
    request: Request,
    session: PanelSession,
) -> MemoryWritten:
    engine, _name = _project(request, project_id)
    service = _service(request, engine)
    meta = _owner(session, body.reason)
    _at_text, now = _at(request)
    write = service.archive if action == "archive" else service.restore
    note = _run(
        lambda: write(
            project_id,
            slug,
            base_revision=body.base_revision,
            meta=meta,
            now=now,
            base_created_at=body.base_created_at,
        )
    )
    return _written(request, engine, project_id, action, note)


@router.post(f"{_PREFIX}/notes/{{slug}}/archive", operation_id="archiveMemoryNote")
async def archive_memory_note(
    project_id: ProjectId, slug: Slug, body: MemoryStatusChange, request: Request, session: Session
) -> MemoryWritten:
    """Archive the note: it leaves the index and the brief and stays searchable as archived."""
    return _set_status("archive", project_id, slug, body, request, session)


@router.post(f"{_PREFIX}/notes/{{slug}}/restore", operation_id="restoreMemoryNote")
async def restore_memory_note(
    project_id: ProjectId, slug: Slug, body: MemoryStatusChange, request: Request, session: Session
) -> MemoryWritten:
    """Restore an archived note to the active notes (the limits apply again)."""
    return _set_status("restore", project_id, slug, body, request, session)


@router.post(f"{_PREFIX}/notes/{{slug}}/revert", operation_id="revertMemoryNote")
async def revert_memory_note(
    project_id: ProjectId, slug: Slug, body: MemoryRevert, request: Request, session: Session
) -> MemoryWritten:
    """Write a new revision that copies the snapshot of ``revision``; history is never rewritten."""
    engine, _name = _project(request, project_id)
    service = _service(request, engine)
    meta = _owner(session, body.reason)
    _at_text, now = _at(request)
    note = _run(
        lambda: service.revert(
            project_id, slug, to_revision=body.revision, base_revision=body.base_revision, meta=meta, now=now
        )
    )
    return _written(request, engine, project_id, "revert", note)


@router.delete(
    f"{_PREFIX}/notes/{{slug}}", operation_id="deleteMemoryNote", status_code=status.HTTP_204_NO_CONTENT
)
async def delete_memory_note(
    project_id: ProjectId,
    slug: Slug,
    request: Request,
    session: Session,
    base_revision: Annotated[int, Query(ge=1, description="The note's current revision.")],
) -> Response:
    """Delete an archived note with its revisions, at once: the owner's delete is the approval (ADR-0052).
    Its pending held writes are closed as rejected."""
    engine, _name = _project(request, project_id)
    service = _service(request, engine)
    meta = _owner(session, "deleted by the owner")
    _at_text, now = _at(request)
    _run(lambda: service.delete(project_id, slug, base_revision=base_revision, meta=meta, now=now))
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# --- review queue (P19.04): panel-only, approval (ADR-0052) ----------------------------------------------


@router.post(f"{_PREFIX}/notes/{{slug}}/confirm", operation_id="confirmMemoryNote")
async def confirm_memory_note(
    project_id: ProjectId, slug: Slug, body: MemoryConfirm, request: Request, session: Session
) -> MemoryWritten:
    """Confirm the note's current revision: an agent's later change to it waits for your review."""
    engine, _name = _project(request, project_id)
    service = _service(request, engine)
    meta = _owner(session, None)
    at, now = _at(request)
    note = _run(lambda: service.confirm(project_id, slug, base_revision=body.base_revision, meta=meta))
    store = MemoryStore(engine)
    return MemoryWritten(
        provenance=(
            f"provenance: project memory of {project_id}, revision r{note.current_revision} of note {slug}"
            f" confirmed by the owner in the panel at {at}; no revision written"
        ),
        project_id=project_id,
        action="confirm",
        note=_view(store, store.list(project_id, include_archived=True), note, now),
    )


@router.get(f"{_PREFIX}/proposals", operation_id="listMemoryProposals")
async def list_memory_proposals(project_id: ProjectId, request: Request) -> MemoryProposals:
    """The agent writes held for your review, oldest first, each with its diff against the note now."""
    engine, _name = _project(request, project_id)
    at, now = _at(request)
    store = MemoryStore(engine)
    notes = {n.slug: n for n in store.list(project_id, include_archived=True)}
    pending = store.pending_proposals(project_id)
    return MemoryProposals(
        provenance=(
            f"provenance: project memory of {project_id}, {len(pending)} agent writes held for the owner's"
            f" review, read by MIA at {at}"
        ),
        project_id=project_id,
        proposals=[_proposal_view(p, notes.get(p.slug), now) for p in pending],
    )


def _decided(
    request: Request, engine: Engine, project_id: str, proposal: Proposal, note: Note | None
) -> MemoryDecision:
    at, now = _at(request)
    store = MemoryStore(engine)
    notes = store.list(project_id, include_archived=True)
    current = note if note is not None else next((n for n in notes if n.slug == proposal.slug), None)
    what = "approved" if proposal.proposal_status == "approved" else "rejected"
    return MemoryDecision(
        provenance=(
            f"provenance: project memory of {project_id}, held {proposal.action} of note {proposal.slug}"
            f" {what} by the owner in the panel at {at}"
        ),
        project_id=project_id,
        proposal=_proposal_view(proposal, current, now),
        note=None if current is None else _view(store, notes, current, now),
    )


ProposalId = Annotated[str, Path(min_length=1, max_length=64)]


def _held(engine: Engine, project_id: str, proposal_id: str) -> Proposal:
    store = MemoryStore(engine)
    with engine.connect() as conn:
        return store.proposal_in(conn, project_id, proposal_id)


@router.post(f"{_PREFIX}/proposals/{{proposal_id}}/approve", operation_id="approveMemoryProposal")
async def approve_memory_proposal(
    project_id: ProjectId, proposal_id: ProposalId, body: MemoryApproval, request: Request, session: Session
) -> MemoryDecision:
    """Apply the held write as a revision through the same checks, or your edited text (Edit and approve)."""
    engine, _name = _project(request, project_id)
    service = _service(request, engine)
    meta = _owner(session, "approved a held agent write", ["panel"])
    _at_text, now = _at(request)
    edit = body.note
    content: NoteContent | None = None
    if edit is not None:
        # a fact field the request leaves out keeps the held write's value; one it sets (null included)
        # replaces it (P19.19)
        kept = edit.model_fields_set
        if "as_of" in kept and "supersedes" in kept:
            as_of, supersedes = edit.as_of, edit.supersedes
        else:
            held = _run(lambda: _held(engine, project_id, proposal_id))
            as_of = edit.as_of if "as_of" in kept else held.as_of
            supersedes = edit.supersedes if "supersedes" in kept else held.supersedes
        content = NoteContent(
            kind="topic",  # the held write's kind is kept
            title=edit.title,
            summary=edit.summary,
            body=edit.body,
            as_of=as_of,
            supersedes=supersedes,
        )
    proposal, note = _run(lambda: service.approve(project_id, proposal_id, meta, now=now, content=content))
    return _decided(request, engine, project_id, proposal, note)


@router.post(f"{_PREFIX}/proposals/{{proposal_id}}/reject", operation_id="rejectMemoryProposal")
async def reject_memory_proposal(
    project_id: ProjectId, proposal_id: ProposalId, body: MemoryRejection, request: Request, session: Session
) -> MemoryDecision:
    """Reject the held write with a reason; the note does not change."""
    engine, _name = _project(request, project_id)
    if body.code is None and not (body.reason or "").strip():
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            {"code": "memory_reason", "message": "memory_reason: a rejection needs a reason"},
        )
    service = _service(request, engine)
    meta = _owner(session, None)
    _at_text, now = _at(request)
    proposal = _run(
        lambda: service.reject(project_id, proposal_id, meta, now=now, reason=body.reason, code=body.code)
    )
    return _decided(request, engine, project_id, proposal, None)


# --- settings (P19.05) -------------------------------------------------------------------------------------


def _settings_view(
    request: Request, project_id: str, shown: memory_settings.MemorySettings
) -> MemorySettingsView:
    at, _now = _at(request)
    return MemorySettingsView(
        provenance=f"provenance: memory settings of project {project_id}, read by MIA at {at} (state.sqlite)",
        project_id=project_id,
        enabled=shown.enabled,
        support_email=shown.support_email,
        review_every_write=shown.review_every_write,
        limits=[MemoryLimitRow(limit=name, value=value) for name, value in plain_limit_rows()],
        rules=RULES_URI,
        rules_page=load_memory_rules(),
    )


@router.get(f"{_PREFIX}/settings", operation_id="getMemorySettings")
async def get_memory_settings(project_id: ProjectId, request: Request) -> MemorySettingsView:
    """Memory on or off, the allow-listed support e-mail, Review every agent write and the limits."""
    engine, _name = _project(request, project_id)
    return _settings_view(request, project_id, memory_settings.load(engine, project_id))


@router.patch(f"{_PREFIX}/settings", operation_id="setMemorySettings")
async def set_memory_settings(
    project_id: ProjectId, body: MemorySettingsPatch, request: Request, _session: Session
) -> MemorySettingsView:
    """Turn memory on or off and set or clear the support e-mail; only the fields sent change."""
    engine, _name = _project(request, project_id)
    sent = body.model_fields_set
    try:
        shown = memory_settings.update(
            engine,
            project_id,
            enabled=body.enabled if "enabled" in sent else None,
            support_email=body.support_email if "support_email" in sent else memory_settings.UNSET,
        )
    except memory_settings.MemorySettingsError as exc:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, {"code": exc.code, "message": str(exc)}
        ) from None
    return _settings_view(request, project_id, shown)


@router.put(f"{_PREFIX}/settings/review", operation_id="setMemoryReviewSetting")
async def set_memory_review_setting(
    project_id: ProjectId, body: MemoryReviewSetting, request: Request, _session: Session
) -> MemorySettingsView:
    """Review every agent write: on, each agent write to the project waits for the owner (panel-only)."""
    engine, _name = _project(request, project_id)
    shown = memory_settings.update(engine, project_id, review_every_write=body.review_every_write)
    return _settings_view(request, project_id, shown)


# --- export (P19.06) ---------------------------------------------------------------------------------------


@router.get(
    f"{_PREFIX}/export",
    operation_id="exportProjectMemory",
    response_class=Response,
    responses={200: {"content": {"application/zip": {}}, "description": "The memory as an Obsidian vault."}},
)
async def export_project_memory(project_id: ProjectId, request: Request) -> Response:
    """The project's memory (active and archived notes) as an Obsidian vault in a deterministic zip."""
    engine, name = _project(request, project_id)
    _at_text, now = _at(request)
    files = vault(MemoryStore(engine), project_id, name, today=now.date())
    return Response(
        content=vault_zip(files),
        media_type="application/zip",
        headers={
            "Content-Disposition": f'attachment; filename="{vault_file_name(project_id)}"',
            "X-Content-Type-Options": "nosniff",
        },
    )


# --- import (P19.07) ---------------------------------------------------------------------------------------


class MemoryImportRow(_Body):
    path: str
    slug: str | None
    outcome: Literal["create", "update", "append", "skip", "refuse"]
    renamed: bool
    held: bool
    revision: int | None
    line: int | None
    rule: str | None
    message: str | None


class MemoryImportReport(_Body):
    provenance: str
    dry_run: bool
    accepted: int
    refused: int
    skipped: int
    renamed: int
    rows: list[MemoryImportRow]


_IMPORT_BODY: Final[dict[str, object]] = {
    "requestBody": {
        "required": True,
        "content": {"application/zip": {"schema": {"type": "string", "format": "binary"}}},
        "description": "A zip of Markdown files (an Obsidian vault), at most 2 MB and 200 files.",
    }
}


async def _upload(request: Request) -> bytes:
    """The request body, refused as soon as it passes the import limit (never read whole first)."""
    data = bytearray()
    async for chunk in request.stream():
        data += chunk
        if len(data) > MAX_ZIP_BYTES:
            raise HTTPException(
                status.HTTP_413_CONTENT_TOO_LARGE,
                {
                    "code": MemoryImportError.code,
                    "message": f"memory_import: an import is at most {MAX_ZIP_BYTES:,} B: import the vault"
                    " in parts",
                },
            )
    return bytes(data)


@router.post(f"{_PREFIX}/import", operation_id="importProjectMemory", openapi_extra=_IMPORT_BODY)
async def import_project_memory(
    project_id: ProjectId,
    request: Request,
    session: Session,
    dry_run: Annotated[bool, Query(description="true: report only, write nothing.")] = True,
) -> MemoryImportReport:
    """Import a zip of Markdown files (an Obsidian vault) into the project's memory; ``dry_run`` first."""
    engine, _name = _project(request, project_id)
    data = await _upload(request)
    service = _service(request, engine)
    meta = WriteMeta(author_kind="import", actor=session.session_id, reason="import", sources=("import",))
    at_text, now = _at(request)

    def run() -> MemoryImportReport:
        files, refused = files_from_zip(data)
        report = import_files(service, project_id, files, meta, now=now, dry_run=dry_run, refused=refused)
        accepted = sum(1 for r in report.rows if r.outcome in ("create", "update", "append"))
        what = "dry run of a memory import" if dry_run else "memory import"
        return MemoryImportReport(
            provenance=f"provenance: {what} into {project_id} by MIA at {at_text} from the uploaded zip",
            dry_run=dry_run,
            accepted=accepted,
            refused=report.count("refuse"),
            skipped=report.count("skip"),
            renamed=len(report.renamed),
            rows=[MemoryImportRow(**vars(r)) for r in report.rows],
        )

    return _run(run)
