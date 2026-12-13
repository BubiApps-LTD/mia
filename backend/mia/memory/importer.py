# SPDX-License-Identifier: AGPL-3.0-only

"""Import Markdown or an Obsidian vault into project memory (P19.07, docs/product/project-memory.md#import).

``import_files`` takes a file set (``path`` + UTF-8 text) and runs every file through the one write pipeline,
``MemoryService`` (kinds and links, budgets, screening, near-duplicates), as ``import`` revisions:

- **Paths** are checked here, before a file is read: ``..`` segments, absolute paths, backslashes, symlinks
  (zip) and non-``.md`` files are refused one by one; more than ``MAX_FILES`` files, or a zip over
  ``MAX_ZIP_BYTES`` (packed or unpacked), is refused whole (``MemoryImportError``).
  A zip member that cannot be read (encrypted, damaged, unsupported compression) is one refused file (P19.11),
  a damaged bzip2 or LZMA stream included (P19.15).
- **Mapping:** the kind is the frontmatter ``kind``, else a hub's file name (``ads.md`` is the ``ads`` hub),
  else ``topic``; the slug is the hub's kind, or the file name in kebab-case ASCII (``CLAUDE.md`` becomes
  ``claude``: reported as renamed). Title and summary come from the frontmatter, else the first heading and
  the first prose line. ``verified_at``, ``review_by``, ``as_of`` and ``supersedes`` are kept when given.
- ``index.md``, ``README.md`` and ``rules.md`` (pages MIA generates in an export) are skipped (``README.md``
  by its exact name, so a topic ``readme`` exported as ``readme.md`` comes back); files under
  ``archive/`` come in archived; ``runlog.md`` brings its ``- YYYY-MM-DD ...`` entries, appended in date
  order, those already in the runlog or a month page skipped.
- An existing slug becomes a new revision on top of the current one unless the content is equal (skipped),
  so a vault exported by MIA re-imports into the same project with zero changes. Import never archives or
  restores a note.
- ``dry_run`` reports what would be accepted, refused (rule and line) and renamed, and writes nothing.

The panel route ``POST /api/projects/{id}/memory/import`` (a zip) and the tool ``memory_import`` (files
directly) both call ``import_files``; a person's import is never held, an agent's follows ``REVIEW_POLICY``.
"""

import io
import lzma
import re
import stat
import unicodedata
import zipfile
import zlib
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime
from typing import Final, Literal

import yaml

from mia.memory.budget import MAX_SLUG_BYTES, MAX_SUMMARY_BYTES, MAX_TITLE_BYTES, MIN_SUMMARY_BYTES, size
from mia.memory.export import ARCHIVE_DIR
from mia.memory.kinds import GENERATED_PAGES, HUB_KINDS, KINDS
from mia.memory.screen import MemoryScreenError
from mia.memory.service import RUNLOG_SLUG, Imported, ImportEntry, ImportNote, MemoryService
from mia.memory.store import MemoryStoreError, NoteContent, WriteMeta

__all__ = [
    "MAX_FILES",
    "MAX_TOOL_BYTES",
    "MAX_ZIP_BYTES",
    "ImportFile",
    "ImportReport",
    "ImportRow",
    "MemoryImportError",
    "files_from_zip",
    "import_files",
    "slug_for",
]

MAX_FILES: Final = 200
MAX_ZIP_BYTES: Final = 2_000_000
MAX_TOOL_BYTES: Final = 200_000
SKIPPED_PAGES: Final = frozenset({"index.md", "rules.md"})
"""Generated pages whose names no note may take (the index, the rules page): skipped in any case."""
README_PAGE: Final = "README.md"
"""The export's README, skipped by its exact name: a topic ``readme`` (``readme.md``) comes back."""

_ENTRY: Final = re.compile(r"^- \d{4}-(?:0[1-9]|1[0-2])-(?:0[1-9]|[12]\d|3[01]) \S")
_HEADING: Final = re.compile(r"^ {0,3}#{1,6}[ \t]+(.*?)[ \t#]*$")
_LIST_MARK: Final = re.compile(r"^(?:[-*+]|\d+[.)])[ \t]+")
_MONTH_PAGE: Final = re.compile(r"runlog-\d{4}-(?:0[1-9]|1[0-2])")
_FRONT_KEYS: Final = ("kind", "title", "summary", "verified_at", "review_by", "as_of", "supersedes")
_DRIVE: Final = re.compile(r"^[A-Za-z]:")

type Outcome = Literal["create", "update", "append", "skip", "refuse"]


class MemoryImportError(MemoryStoreError):
    """The file set as a whole is refused (too many files, too large, not a zip); nothing was read."""

    code = "memory_import"


@dataclass(frozen=True)
class ImportFile:
    path: str
    content: str


@dataclass(frozen=True)
class ImportRow:
    """One file (or runlog entry) of the report. ``rule`` and ``line`` say why a file is refused: the error
    code, or the screening rule (``secret``, ``credential``, ...) with the line in the file."""

    path: str
    slug: str | None
    outcome: Outcome
    renamed: bool = False
    held: bool = False
    revision: int | None = None
    line: int | None = None
    rule: str | None = None
    message: str | None = None


@dataclass(frozen=True)
class ImportReport:
    dry_run: bool
    rows: tuple[ImportRow, ...]

    def count(self, outcome: Outcome) -> int:
        return sum(1 for r in self.rows if r.outcome == outcome)

    @property
    def renamed(self) -> tuple[ImportRow, ...]:
        return tuple(r for r in self.rows if r.renamed)


# --- the file set -------------------------------------------------------------------------------------------


def path_problem(path: str) -> str | None:
    """Why ``path`` is refused before reading, or ``None``."""
    if not path or "\\" in path:
        return "a path with a backslash is refused; use / between folders"
    if path.startswith("/") or _DRIVE.match(path):
        return "an absolute path is refused; give paths inside the vault"
    if ".." in path.split("/"):
        return "a path with .. is refused; give paths inside the vault"
    if not path.lower().endswith(".md"):
        return "only Markdown (.md) files are imported"
    return None


def files_from_zip(data: bytes) -> tuple[list[ImportFile], list[ImportRow]]:
    """The ``.md`` files of a zip and the rows of the entries refused before reading (paths, symlinks)."""
    if len(data) > MAX_ZIP_BYTES:
        raise MemoryImportError(
            f"memory_import: the zip is {len(data):,} B; an import is at most {MAX_ZIP_BYTES:,} B: import"
            " the vault in parts"
        )
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as exc:
        raise MemoryImportError("memory_import: the upload is not a zip file") from exc
    with archive:
        entries = [i for i in archive.infolist() if not i.is_dir()]
        if len(entries) > MAX_FILES:
            raise MemoryImportError(
                f"memory_import: the zip holds {len(entries):,} files; an import is at most {MAX_FILES}"
                " files: import the vault in parts"
            )
        unpacked = sum(i.file_size for i in entries)
        if unpacked > MAX_ZIP_BYTES:
            raise MemoryImportError(
                f"memory_import: the zip unpacks to {unpacked:,} B; an import is at most {MAX_ZIP_BYTES:,} B"
            )
        files: list[ImportFile] = []
        refused: list[ImportRow] = []
        for info in entries:
            path = info.filename
            problem = path_problem(path)
            if problem is None and stat.S_ISLNK(info.external_attr >> 16):
                problem = "a symlink is refused; put the file itself in the vault"
            if problem is not None:
                refused.append(_refused(path, "memory_import", f"memory_import: {problem}"))
                continue
            unreadable = _unreadable(info)
            if unreadable is None:
                try:
                    with archive.open(info) as handle:
                        raw = handle.read(MAX_ZIP_BYTES + 1)
                except (
                    RuntimeError,
                    NotImplementedError,
                    zipfile.BadZipFile,
                    zlib.error,
                    EOFError,
                    OSError,  # a damaged bzip2 stream (P19.15)
                    lzma.LZMAError,  # a damaged LZMA stream (P19.15)
                ):
                    # P19.11: a member zipfile cannot read is that file's refusal, not a failed preview
                    unreadable = "the file cannot be read from the zip (damaged or an unsupported format)"
            if unreadable is not None:
                refused.append(_refused(path, "memory_import", f"memory_import: {unreadable}"))
                continue
            try:
                text = raw.decode("utf-8")
            except UnicodeDecodeError:
                refused.append(_refused(path, "memory_import", "memory_import: the file is not UTF-8 text"))
                continue
            files.append(ImportFile(path, text))
        return files, refused


def _unreadable(info: zipfile.ZipInfo) -> str | None:
    """Why a member is refused before opening it: an encrypted member has no password to read it with."""
    if info.flag_bits & 0x1:
        return "the file is encrypted; put it in the zip without a password"
    return None


# --- mapping ------------------------------------------------------------------------------------------------


def slug_for(stem: str) -> str:
    """A file name in kebab-case ASCII, at most ``MAX_SLUG_BYTES``, cut at a hyphen."""
    ascii_text = unicodedata.normalize("NFKD", stem).encode("ascii", "ignore").decode("ascii").lower()
    slug = re.sub(r"[^a-z0-9]+", "-", ascii_text).strip("-")
    if len(slug) > MAX_SLUG_BYTES:
        slug = (
            slug[:MAX_SLUG_BYTES].rsplit("-", 1)[0] if "-" in slug[:MAX_SLUG_BYTES] else slug[:MAX_SLUG_BYTES]
        )
    slug = slug.strip("-") or "note"
    if slug in KINDS or slug in GENERATED_PAGES or slug.startswith("runlog-"):
        slug = f"{slug[: MAX_SLUG_BYTES - 5]}-note"
    return slug


def _cut(text: str, limit: int) -> str:
    if size(text) <= limit:
        return text
    cut = text.encode("utf-8")[: limit - 3].decode("utf-8", errors="ignore")
    return cut.rsplit(" ", 1)[0].rstrip(" ,;:.") + "..." if " " in cut else cut + "..."


def _scalar(value: object) -> str | None:
    if value is None:
        return None
    if isinstance(value, datetime | date):
        return value.isoformat()
    if isinstance(value, str | int | float) and not isinstance(value, bool):
        return str(value)
    return None


_DATE: Final = re.compile(r"\d{4}-\d{2}-\d{2}")
DATE_KEYS: Final = ("verified_at", "review_by", "as_of")


def _date(front: dict[str, object], key: str) -> str | None:
    """A frontmatter date as ``YYYY-MM-DD`` (a YAML date or a quoted string); anything else refuses the file
    (P19 review r1: a bad date used to abort the whole import)."""
    value = front.get(key)
    if value is None:
        return None
    if isinstance(value, datetime):
        value = value.date()
    text = value.isoformat() if isinstance(value, date) else _scalar(value)
    if text is not None and _DATE.fullmatch(text):
        try:
            date.fromisoformat(text)
        except ValueError:
            pass
        else:
            return text
    shown = repr(text[:40]) if text is not None else "not a date"
    raise MemoryImportError(
        f"memory_import: {key} is {shown}; write a date such as 2026-01-31 or leave it out"
    )


class _FrontmatterLoader(yaml.SafeLoader):
    """PyYAML's safe loader, except an impossible unquoted date (``2026-02-30``) stays its text, so the
    per-file date check refuses that file instead of the import aborting (P19.12)."""


def _timestamp_or_text(loader: yaml.SafeLoader, node: yaml.ScalarNode) -> date | str:
    try:
        return loader.construct_yaml_timestamp(node)
    except (ValueError, OverflowError):
        return str(loader.construct_scalar(node))


_FrontmatterLoader.add_constructor("tag:yaml.org,2002:timestamp", _timestamp_or_text)


def _split(text: str) -> tuple[dict[str, object], str, int]:
    """The frontmatter (keys MIA reads), the body and how many lines come before the body."""
    if not text.startswith("---\n"):
        return {}, text, 0
    end = text.find("\n---\n", 3)
    if end < 0:
        if text.endswith("\n---"):
            end = len(text) - 4
        else:
            return {}, text, 0
    head = text[4:end]
    try:
        loaded = yaml.load(head, Loader=_FrontmatterLoader) if head.strip() else {}  # noqa: S506 safe loader
    except yaml.YAMLError as exc:
        raise MemoryImportError("memory_import: the frontmatter is not valid YAML") from exc
    if not isinstance(loaded, dict):
        raise MemoryImportError("memory_import: the frontmatter is not a set of key: value pairs")
    body = text[end + 5 :]
    return loaded, body, text[: end + 5].count("\n")


def _title(front: dict[str, object], body: str, stem: str) -> str:
    title = _scalar(front.get("title"))
    if title is not None:
        return title  # as given: the pipeline checks it
    for line in body.split("\n"):
        heading = _HEADING.match(line)
        if heading and heading.group(1).strip():
            title = heading.group(1)
            break
    return _cut(" ".join((title or stem).split()) or stem, MAX_TITLE_BYTES)


def _summary(front: dict[str, object], body: str, title: str, path: str) -> str:
    summary = _scalar(front.get("summary"))
    if summary is not None:
        return summary
    line = next(
        (
            _LIST_MARK.sub("", s.strip())
            for s in body.split("\n")
            if s.strip() and not _HEADING.match(s) and not s.strip().startswith(("```", "~~~", ">", "|"))
        ),
        "",
    )
    line = " ".join(line.split())
    if size(line) < MIN_SUMMARY_BYTES:
        line = f"{title}: imported from {path}"
    if size(line) < MIN_SUMMARY_BYTES:
        line = f"{line} (imported note)"
    return _cut(line, MAX_SUMMARY_BYTES)


@dataclass
class _Plan:
    notes: list[ImportNote]
    entries: list[ImportEntry]
    rows: dict[str, ImportRow]  # skipped and refused before the pipeline, by path
    renamed: set[str]
    offsets: dict[str, int]  # lines before the body, by path
    order: list[str]


def _plan(files: Sequence[ImportFile]) -> _Plan:
    plan = _Plan([], [], {}, set(), {}, [])
    taken: dict[str, str] = {}
    for item in sorted(files, key=lambda f: f.path):
        path = item.path
        plan.order.append(path)
        problem = path_problem(path)
        if problem is not None:
            plan.rows[path] = _refused(path, "memory_import", f"memory_import: {problem}")
            continue
        name = path.rsplit("/", 1)[-1]
        folder = path[: -len(name)].rstrip("/")
        if folder == "" and (name == README_PAGE or name.lower() in SKIPPED_PAGES):
            plan.rows[path] = ImportRow(path, None, "skip", message="a page MIA generates; not a note")
            continue
        text = item.content.removeprefix("﻿").replace("\r\n", "\n").replace("\r", "\n")
        try:
            front, body, offset = _split(text)
        except MemoryImportError as exc:
            plan.rows[path] = _refused(path, exc.code, str(exc), line=1)
            continue
        plan.offsets[path] = offset
        stem = name[:-3]
        archived = folder == ARCHIVE_DIR or folder.startswith(f"{ARCHIVE_DIR}/")
        if folder == "" and stem == RUNLOG_SLUG:
            plan.entries += [
                ImportEntry(path, offset + number, line.rstrip())
                for number, line in enumerate(body.split("\n"), start=1)
                if _ENTRY.match(line)
            ]
            continue
        try:
            dates = {key: _date(front, key) for key in DATE_KEYS}
        except MemoryImportError as exc:
            plan.rows[path] = _refused(path, exc.code, str(exc), line=1)
            continue
        kind = _scalar(front.get("kind"))
        if kind is None:
            kind = stem if stem in HUB_KINDS else "runlog" if _MONTH_PAGE.fullmatch(stem) else "topic"
        if kind in HUB_KINDS:
            slug = kind
        elif kind == "runlog" and _MONTH_PAGE.fullmatch(stem):
            slug = stem
        else:
            slug = slug_for(stem)
        if slug in taken:
            if kind in HUB_KINDS or kind == "runlog":
                plan.rows[path] = _refused(
                    path,
                    "memory_kind",
                    f"memory_kind: {taken[slug]} already brings the {slug!r} note in this import",
                )
                continue
            base, number = slug, 2
            while slug in taken:
                suffix = f"-{number}"
                slug = f"{base[: MAX_SLUG_BYTES - len(suffix)].rstrip('-')}{suffix}"
                number += 1
        taken[slug] = path
        if slug != stem:
            plan.renamed.add(path)
        title = _title(front, body, stem)
        content = NoteContent(
            kind=kind,
            title=title,
            summary=_summary(front, body, title, path),
            body=body,
            verified_at=dates["verified_at"],
            review_by=dates["review_by"],
            as_of=dates["as_of"],
            supersedes=_scalar(front.get("supersedes")),
        )
        plan.notes.append(ImportNote(path, slug, content, "archived" if archived else "active"))
    return plan


def _refused(
    path: str, rule: str, message: str, *, slug: str | None = None, line: int | None = None
) -> ImportRow:
    return ImportRow(path, slug, "refuse", line=line, rule=rule, message=message)


def _row(done: Imported, plan: _Plan) -> ImportRow:
    renamed = done.path in plan.renamed
    if done.error is not None:
        rule, line = done.error.code, done.line
        if isinstance(done.error, MemoryScreenError) and done.error.findings:
            first = done.error.findings[0]
            rule = first.rule
            if done.line is None:
                line = first.line + plan.offsets.get(done.path, 0) if first.field == "body" else None
        return ImportRow(
            done.path, done.slug, "refuse", renamed=renamed, line=line, rule=rule, message=str(done.error)
        )
    held = done.proposal is not None
    revision = done.note.current_revision if done.note is not None and not held else None
    return ImportRow(
        done.path,
        done.slug,
        done.outcome,  # type: ignore[arg-type]
        renamed=renamed,
        held=held,
        revision=revision,
        line=done.line,
    )


def import_files(
    service: MemoryService,
    project_id: str,
    files: Sequence[ImportFile],
    meta: WriteMeta,
    *,
    now: datetime,
    dry_run: bool,
    agent: bool = False,
    refused: Sequence[ImportRow] = (),
) -> ImportReport:
    """Import ``files`` into one project (U-09). ``refused`` are rows already refused before reading (zip
    entries); more than ``MAX_FILES`` files in all is refused whole."""
    if len(files) + len(refused) > MAX_FILES:
        raise MemoryImportError(
            f"memory_import: {len(files) + len(refused):,} files; an import is at most {MAX_FILES} files:"
            " import the vault in parts"
        )
    paths = [f.path for f in files]
    if len(set(paths)) != len(paths):
        raise MemoryImportError("memory_import: a path occurs twice in the file set")
    plan = _plan(files)
    done = service.import_notes(
        project_id, plan.notes, plan.entries, meta, now=now, dry_run=dry_run, agent=agent
    )
    rows = [*refused, *plan.rows.values(), *(_row(d, plan) for d in done)]
    return ImportReport(dry_run, tuple(sorted(rows, key=lambda r: (r.path, r.line or 0))))
