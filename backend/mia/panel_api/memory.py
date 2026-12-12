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

A write is authored ``owner`` with the panel session ID as actor and is born confirmed (the store sets
``confirmed_revision``); it is never held for review. A refusal answers ``{"detail": {"code", "message"}}``
with the pipeline's code (``memory_budget``, ``memory_screen``, ``memory_conflict``, ``memory_duplicate``,
...): 404 for ``memory_not_found``, 409 for a conflict, an existing slug or a wrong state, else 422. The
panel gets the raw Markdown (its renderer sanitizes it); agents get it escaped from the memory tools. An
unknown project is 404 (U-09). Confirm and review routes come with P19.
"""

import re
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Annotated, Final, Literal

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request, Response, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import Engine

from mia.mcp.memory_tools import RULES_URI, Kind, matching_line, revision_diff
from mia.mcp.resources import load_memory_rules
from mia.memory import settings as memory_settings
from mia.memory.budget import MAX_ACTIVE_BODY_BYTES, MAX_ACTIVE_NOTES, plain_limit_rows, size
from mia.memory.export import vault, vault_file_name, vault_zip
from mia.memory.freshness import is_stale, superseded_by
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
    action: Literal["create", "update", "archive", "restore", "revert"]
    note: MemoryNoteView


class MemoryNoteWrite(_Body):
    kind: Kind
    title: str = Field(min_length=1, max_length=200)
    summary: str = Field(min_length=1, max_length=300)
    body: str = Field(max_length=20_000)
    base_revision: int | None = Field(default=None, ge=1)
    """Absent to create; the current revision to replace the note whole."""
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
    pending = {p.slug for p in store.pending_proposals(project_id)}
    marks = superseded_by(every)
    authors = {n.slug: _author(store, project_id, n.slug) for n in every}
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
        )
        for n in every
        if n.status == "archived"
    ]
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
    base = body.base_revision
    note = _run(lambda: service.update(project_id, slug, content, base_revision=base, meta=meta, now=now))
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
    note = _run(lambda: write(project_id, slug, base_revision=body.base_revision, meta=meta, now=now))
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
