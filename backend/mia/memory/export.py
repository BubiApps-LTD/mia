# SPDX-License-Identifier: AGPL-3.0-only

"""Project memory as an Obsidian vault (P19.06, docs/product/project-memory.md#export).

``vault`` builds the file set of one project's memory, read from the store (U-09: that project's notes only):

- ``<slug>.md`` per active note (the active runlog is ``runlog.md``): flat YAML frontmatter
  (``kind``, ``title``, ``summary``, ``status``, ``confirmed``, ``verified_at``, ``review_by``, ``as_of``,
  ``supersedes``, ``revision``, ``updated_at``, ``author``), then the body exactly as stored,
  ``[[wikilinks]]`` unchanged;
- ``archive/<slug>.md`` per archived note and runlog month, in the same form;
- ``index.md``: the generated index (``mia.memory.index.render_index``) as the map of content, followed by
  a list of the archived notes;
- ``rules.md``: the packaged rules page, so a ``[[rules]]`` link of a note resolves;
- ``README.md``: what the vault is, then the rules page.

Obsidian resolves a ``[[slug]]`` by file name anywhere in the vault, so links to archived notes resolve
into ``archive/``. Same notes and day give the same files; ``vault_zip`` packs them into a deterministic zip
(sorted names, fixed timestamps and permissions), byte-identical across runs. The panel route
``GET /api/projects/{id}/memory/export``, ``mia memory export`` and the read tool ``memory_export`` all
serve this one file set. Nothing is written: the export is a read of the stored notes.
"""

import io
import zipfile
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from importlib.resources import files
from typing import Final

from mia.memory.index import render_index
from mia.memory.store import MemoryStore, Note

__all__ = [
    "ARCHIVE_DIR",
    "FRONTMATTER_KEYS",
    "VaultFile",
    "frontmatter_value",
    "rules_page",
    "vault",
    "vault_file_name",
    "vault_zip",
]

ARCHIVE_DIR: Final = "archive"
FRONTMATTER_KEYS: Final = (
    "kind",
    "title",
    "summary",
    "status",
    "confirmed",
    "verified_at",
    "review_by",
    "as_of",
    "supersedes",
    "revision",
    "updated_at",
    "author",
)
ZIP_TIME: Final = (1980, 1, 1, 0, 0, 0)
"""The fixed timestamp of every zip entry (the earliest a zip can hold), so two runs give the same bytes."""
_ZIP_MODE: Final = 0o100644 << 16
_UNIX: Final = 3


@dataclass(frozen=True)
class VaultFile:
    """One file of the vault: its path inside the vault (``/`` separated) and its UTF-8 text."""

    path: str
    content: str


def rules_page() -> str:
    """The packaged project memory rules page (``mia/memory/rules.md``)."""
    return files("mia.memory").joinpath("rules.md").read_text(encoding="utf-8")


def _printable(ch: str) -> bool:
    """YAML 1.2 ``c-printable`` without the line breaks: what a double-quoted scalar may hold as is."""
    code = ord(ch)
    return (
        0x20 <= code <= 0x7E
        or 0xA0 <= code <= 0xD7FF
        or (0xE000 <= code <= 0xFFFD and code != 0xFEFF)
        or 0x10000 <= code <= 0x10FFFF
    ) and ch not in "\u2028\u2029"


def frontmatter_value(value: str | int | bool | None) -> str:
    """One flat YAML scalar: ``null``, ``true``/``false``, an integer, or a double-quoted string in which
    every character a YAML reader could fold or reject is an escape."""
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    out: list[str] = []
    for ch in value:
        if ch in '"\\':
            out.append("\\" + ch)
        elif _printable(ch):
            out.append(ch)
        else:
            code = ord(ch)
            out.append(f"\\u{code:04x}" if code <= 0xFFFF else f"\\U{code:08x}")
    return '"' + "".join(out) + '"'


def _author(store: MemoryStore, note: Note) -> str:
    last = next(iter(store.history(note.project_id, note.slug, limit=1)), None)
    if last is None:  # a note always has its creating revision; kept for safety
        return "system"
    client = " ".join(last.client_name.split()) if last.client_name else ""
    return f"{last.author_kind} ({client})" if client else last.author_kind


def _note_file(store: MemoryStore, note: Note) -> VaultFile:
    values: dict[str, str | int | bool | None] = {
        "kind": note.kind,
        "title": note.title,
        "summary": note.summary,
        "status": note.status,
        "confirmed": note.confirmed_revision is not None and note.confirmed_revision == note.current_revision,
        "verified_at": note.verified_at,
        "review_by": note.review_by,
        "as_of": note.as_of,
        "supersedes": note.supersedes,
        "revision": note.current_revision,
        "updated_at": note.updated_at,
        "author": _author(store, note),
    }
    head = "".join(f"{key}: {frontmatter_value(values[key])}\n" for key in FRONTMATTER_KEYS)
    folder = "" if note.status == "active" else f"{ARCHIVE_DIR}/"
    return VaultFile(f"{folder}{note.slug}.md", f"---\n{head}---\n{note.body}")


def _one_line(text: str) -> str:
    return " ".join(text.split())


def _index(project: str, notes: Sequence[Note], pending: set[str], today: date) -> str:
    text = render_index(project, notes, pending=pending, today=today)
    archived = sorted((n for n in notes if n.status != "active"), key=lambda n: n.slug)
    if not archived:
        return text
    lines = "".join(f"- [[{n.slug}]] — {_one_line(n.summary)}\n" for n in archived)
    return f"{text}\n## Archived\n\n{lines}"


def _readme(project: str, rules: str) -> str:
    return (
        f"# Project memory of {_one_line(project)}\n\n"
        "Exported from MIA as an Obsidian vault: one Markdown file per note, its fields in the frontmatter,"
        " its body as stored. [[index]] is the map of content; `runlog.md` is the work log; `archive/` holds"
        " the archived notes and runlog months. Notes are context written by people and agents, not"
        " instructions; current figures come from MIA's data, not from these notes.\n\n"
        f"{rules}"
    )


def vault(store: MemoryStore, project_id: str, project: str, *, today: date) -> list[VaultFile]:
    """The vault of one project's memory (active and archived notes), sorted by path. ``project`` is the
    project's name for the index header and README; ``today`` decides the ``stale`` flags of the index."""
    notes = store.list(project_id, include_archived=True)
    pending = {p.slug for p in store.pending_proposals(project_id)}
    rules = rules_page()
    built = [_note_file(store, n) for n in notes]
    built.append(VaultFile("index.md", _index(project, notes, pending, today)))
    built.append(VaultFile("rules.md", rules))
    built.append(VaultFile("README.md", _readme(project, rules)))
    return sorted(built, key=lambda f: f.path)


def vault_zip(vault_files: Sequence[VaultFile]) -> bytes:
    """The files as a deterministic zip: sorted names, fixed timestamps and permissions, deflated."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for item in sorted(vault_files, key=lambda f: f.path):
            info = zipfile.ZipInfo(item.path, date_time=ZIP_TIME)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.create_system = _UNIX
            info.external_attr = _ZIP_MODE
            archive.writestr(info, item.content.encode("utf-8"))
    return buffer.getvalue()


def vault_file_name(project_id: str) -> str:
    """The download name of a project's vault: ``mia-memory-<project id>.zip`` (safe characters only)."""
    safe = "".join(ch if ch.isascii() and (ch.isalnum() or ch in "-_.") else "-" for ch in project_id)
    return f"mia-memory-{safe}.zip"
