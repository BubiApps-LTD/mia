# SPDX-License-Identifier: AGPL-3.0-only

"""P19.07: Markdown files or an Obsidian vault imported into project memory (``mia.memory.importer``).

- The P19.06 golden export re-imports into an empty project (same notes, statuses and runlog entries), and
  then into the same project, and into the project it came from, with zero changes.
- A zip with ``../x.md``, a symlink, a 5 KB note and a vault secret gives four refusals (rule and line) and
  imports the rest; more than 200 files or more than 2 MB is refused whole; a dry run writes nothing.
- A ``CLAUDE.md`` comes in as the ``claude`` topic (renamed); a hub file name maps to the hub; an existing
  slug with other content becomes a new ``import`` revision on top of the current one, unconfirmed.
- ``memory_import`` (scope ``memory``, at most 200,000 B per call) takes files directly; an agent's import
  follows ``REVIEW_POLICY`` (a ``decisions`` note is held for the owner).
- ``POST /api/projects/{id}/memory/import`` takes a zip: dry run, then apply (the panel test is
  ``panel/src/projects/memory/memory-import.test.tsx``).
"""

import io
import json
import secrets
import sqlite3
import stat
import zipfile
from collections.abc import Iterator
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, func, select

from mia.app import create_app
from mia.demo.generator import write_demo
from mia.demo.identity import ADS_PROJECT_ID, PROJECT_NAMES
from mia.mcp.memory_write_tools import MemoryWriteToolService
from mia.mcp.reader import Caller, ReadError
from mia.memory.budget import MAX_ACTIVE_NOTES, MAX_NOTE_BODY_BYTES
from mia.memory.export import vault
from mia.memory.importer import (
    MAX_FILES,
    MAX_ZIP_BYTES,
    ImportFile,
    MemoryImportError,
    files_from_zip,
    import_files,
    slug_for,
)
from mia.memory.service import MemoryService
from mia.memory.store import MemoryStore, NoteContent, WriteMeta
from mia.panel_api.security import CSRF_HEADER, SESSION_COOKIE, csrf_token
from mia.state.projects import ProjectStore
from mia.state.records import SqliteRecordStore, credential_record_id
from mia.state.schema import memory_proposals, memory_revisions
from mia.vault import REDACTOR, MasterKey, Vault
from tests._admin_setup import setup_code
from tests.unit.test_memory_export import NOW, OWNER, PROJECT, TODAY, _seed

EMPTY = "prj-empty"
OTHER = "prj-other"
IMPORT = WriteMeta(author_kind="import", actor="panel-session-1", reason="import", sources=("import",))
GOOD = "# Store listing\n\nThe store listing leads with the daily puzzle screenshot.\n"


def _engine(tmp_path: Path) -> Engine:
    from mia.state import open_state

    path = tmp_path / "state.sqlite"
    engine = open_state(path)
    with sqlite3.connect(path) as conn:
        for project, name in ((PROJECT, PROJECT_NAMES[0]), (OTHER, "Other"), (EMPTY, "Empty")):
            conn.execute(
                "INSERT INTO projects (project_id, name, aliases, created_at) VALUES (?, ?, '[]', ?)",
                (project, name, NOW.strftime("%Y-%m-%dT%H:%M:%SZ")),
            )
    return engine


def _exported(engine: Engine) -> list[ImportFile]:
    return [
        ImportFile(f.path, f.content)
        for f in vault(MemoryStore(engine), PROJECT, PROJECT_NAMES[0], today=TODAY)
    ]


def _state(engine: Engine, project: str) -> tuple[Any, ...]:
    store = MemoryStore(engine)
    notes = store.list(project, include_archived=True)
    with engine.connect() as conn:
        revisions = conn.execute(
            select(func.count()).select_from(memory_revisions).where(memory_revisions.c.project_id == project)
        ).scalar_one()
        proposals = conn.execute(
            select(func.count()).select_from(memory_proposals).where(memory_proposals.c.project_id == project)
        ).scalar_one()
    return tuple(notes), revisions, proposals


def _zip(entries: list[tuple[str, str]], *, symlinks: tuple[str, ...] = ()) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, content in entries:
            info = zipfile.ZipInfo(name, date_time=(2026, 1, 1, 0, 0, 0))
            info.create_system = 3
            info.compress_type = zipfile.ZIP_DEFLATED
            mode = (stat.S_IFLNK | 0o777) if name in symlinks else (stat.S_IFREG | 0o644)
            info.external_attr = mode << 16
            archive.writestr(info, content.encode("utf-8"))
    return buffer.getvalue()


def _topic(title: str, summary: str, body: str) -> str:
    return f'---\nkind: topic\ntitle: "{title}"\nsummary: "{summary}"\n---\n{body}'


# --- the golden export round trip ---------------------------------------------------------------------------


def test_the_golden_export_reimports_into_an_empty_project_and_again_with_zero_changes(
    tmp_path: Path,
) -> None:
    engine = _engine(tmp_path)
    _seed(engine)
    files = _exported(engine)
    service = MemoryService(engine)
    other = _state(engine, OTHER)

    dry = import_files(service, EMPTY, files, IMPORT, now=NOW, dry_run=True)
    assert _state(engine, EMPTY) == ((), 0, 0)  # a dry run writes nothing
    assert dry.count("refuse") == 0, [r for r in dry.rows if r.outcome == "refuse"]
    by_path = {r.path: r for r in dry.rows if r.line is None}
    assert {p: r.outcome for p, r in by_path.items()} == {
        "README.md": "skip",
        "ads.md": "create",
        "archive/old-paywall.md": "create",
        "campaign-naming.md": "create",
        "index.md": "skip",
        "overview.md": "create",
        "rules.md": "skip",
    }
    assert [r.outcome for r in dry.rows if r.path == "runlog.md"] == ["append", "append"]
    assert dry.renamed == ()

    applied = import_files(service, EMPTY, files, IMPORT, now=NOW, dry_run=False)
    assert [(r.path, r.outcome) for r in applied.rows] == [(r.path, r.outcome) for r in dry.rows]
    store = MemoryStore(engine)
    source = {n.slug: n for n in store.list(PROJECT, include_archived=True)}
    copied = {n.slug: n for n in store.list(EMPTY, include_archived=True)}
    assert set(copied) == set(source)
    for slug, note in source.items():
        mine = copied[slug]
        assert (mine.kind, mine.title, mine.summary, mine.body, mine.status) == (
            note.kind,
            note.title,
            note.summary,
            note.body,
            note.status,
        ), slug
        if slug != "runlog":
            assert (mine.verified_at, mine.review_by) == (note.verified_at, note.review_by), slug
        assert mine.confirmed_revision is None  # an import is unconfirmed
        assert store.history(EMPTY, slug, limit=1)[0].author_kind == "import"

    for project in (EMPTY, PROJECT):  # the same vault again: zero changes
        before = _state(engine, project)
        again = import_files(service, project, files, IMPORT, now=NOW + timedelta(hours=1), dry_run=False)
        assert {r.outcome for r in again.rows} == {"skip"}, project
        assert _state(engine, project) == before, project
    assert _state(engine, OTHER) == other  # U-09: no other project changed


def test_runlog_entries_append_in_date_order_and_skip_known_ones(tmp_path: Path) -> None:
    engine = _engine(tmp_path)
    service = MemoryService(engine)
    service.log(EMPTY, "Already here", [], OWNER, now=NOW - timedelta(days=5))
    known = MemoryStore(engine).get(EMPTY, "runlog").body.split("\n")[-2]
    runlog = f"# Runlog\n\n- 2026-12-03 Claude: Third\n{known}\n- 2026-12-01 Claude: First\nnot an entry\n"
    report = import_files(service, EMPTY, [ImportFile("runlog.md", runlog)], IMPORT, now=NOW, dry_run=False)
    assert [(r.line, r.outcome) for r in report.rows] == [(3, "append"), (4, "skip"), (5, "append")]
    body = MemoryStore(engine).get(EMPTY, "runlog").body
    assert body.index(known) < body.index("First") < body.index("Third")


# --- refusals -----------------------------------------------------------------------------------------------


@pytest.fixture
def secret_service(tmp_path: Path) -> Iterator[tuple[MemoryService, Engine, str]]:
    engine = _engine(tmp_path)
    key = MasterKey.generate()
    value = "rcsk_" + secrets.token_urlsafe(24)
    Vault(key, SqliteRecordStore(engine)).put(
        credential_record_id("conn-rc-a"), json.dumps({"secret_key": value, "project_id": "projx"})
    )
    REDACTOR.clear()
    yield MemoryService(engine, vault=Vault(key, SqliteRecordStore(engine))), engine, value
    REDACTOR.clear()


def test_a_bad_zip_gives_four_refusals_and_imports_the_rest(
    secret_service: tuple[MemoryService, Engine, str],
) -> None:
    service, engine, value = secret_service
    big = "# Big\n\n" + "\n".join(
        f"- fact {n}: a line that fills the note past its limit." for n in range(110)
    )
    data = _zip(
        [
            ("../x.md", GOOD),
            ("link.md", "store-listing.md"),
            ("big-note.md", _topic("Big note", "A note far larger than one note may be", big)),
            (
                "leak.md",
                _topic("Leaked key", "Where the RevenueCat key was pasted", f"# Leak\n\nkey {value}\n"),
            ),
            ("store-listing.md", _topic("Store listing", "How the store listing leads", GOOD)),
            ("notes/Paywall Tests.md", "# Paywall tests\n\nThe annual plan won against the weekly one.\n"),
        ],
        symlinks=("link.md",),
    )
    files, refused = files_from_zip(data)
    assert [f.path for f in files] == ["big-note.md", "leak.md", "store-listing.md", "notes/Paywall Tests.md"]
    report = import_files(service, EMPTY, files, IMPORT, now=NOW, dry_run=False, refused=refused)
    rows = {r.path: r for r in report.rows}
    assert {p: (r.outcome, r.rule) for p, r in rows.items() if r.outcome == "refuse"} == {
        "../x.md": ("refuse", "memory_import"),
        "link.md": ("refuse", "memory_import"),
        "big-note.md": ("refuse", "memory_budget"),
        "leak.md": ("refuse", "secret"),
    }
    assert rows["leak.md"].line == 8  # the body's line 3 after five frontmatter lines
    assert all(value not in (r.message or "") for r in report.rows)
    assert rows["store-listing.md"].outcome == "create"
    paywall = rows["notes/Paywall Tests.md"]
    assert (paywall.outcome, paywall.slug, paywall.renamed) == ("create", "paywall-tests", True)
    assert [n.slug for n in MemoryStore(engine).list(EMPTY)] == ["paywall-tests", "store-listing"]
    note = MemoryStore(engine).get(EMPTY, "paywall-tests")
    assert note.title == "Paywall tests"
    assert note.summary == "The annual plan won against the weekly one."


def test_too_many_files_or_bytes_are_refused_whole(tmp_path: Path) -> None:
    engine = _engine(tmp_path)
    service = MemoryService(engine)
    many = [(f"n{n}.md", GOOD) for n in range(MAX_FILES + 1)]
    with pytest.raises(MemoryImportError, match="at most 200 files"):
        files_from_zip(_zip(many))
    with pytest.raises(MemoryImportError, match="at most 200 files"):
        import_files(service, EMPTY, [ImportFile(p, c) for p, c in many], IMPORT, now=NOW, dry_run=True)
    with pytest.raises(MemoryImportError, match="2,000,000 B"):
        files_from_zip(b"x" * (MAX_ZIP_BYTES + 1))
    with pytest.raises(MemoryImportError, match="unpacks"):
        files_from_zip(_zip([("big.md", "a" * (MAX_ZIP_BYTES + 1))]))
    with pytest.raises(MemoryImportError, match="not a zip"):
        files_from_zip(b"not a zip")
    files, refused = files_from_zip(_zip([("image.png", "x"), ("a\\b.md", GOOD), ("/abs.md", GOOD)]))
    assert files == []
    assert [r.rule for r in refused] == ["memory_import"] * 3
    assert _state(engine, EMPTY) == ((), 0, 0)


# --- mapping ------------------------------------------------------------------------------------------------


def test_claude_md_hub_names_and_an_existing_slug(tmp_path: Path) -> None:
    engine = _engine(tmp_path)
    service = MemoryService(engine)
    service.create(
        EMPTY,
        "ads",
        NoteContent(
            kind="ads", title="Ads", summary="Which ad networks run and how they are named", body="# Ads\n"
        ),
        OWNER,
        now=NOW - timedelta(days=1),
    )
    claude = (
        f"# Project notes\n\n{PROJECT_NAMES[0]} is a daily puzzle app; see [[ads]].\n\n"
        "## Conventions\n\n- English.\n"
    )
    files = [
        ImportFile("CLAUDE.md", claude),
        ImportFile("ads.md", "# Ads\n\nMeta and Apple Ads run; names follow country_network_goal.\n"),
    ]
    report = import_files(service, EMPTY, files, IMPORT, now=NOW, dry_run=False)
    rows = {r.path: r for r in report.rows}
    assert (rows["CLAUDE.md"].slug, rows["CLAUDE.md"].outcome, rows["CLAUDE.md"].renamed) == (
        "claude",
        "create",
        True,
    )
    assert (rows["ads.md"].slug, rows["ads.md"].outcome, rows["ads.md"].revision) == ("ads", "update", 2)
    store = MemoryStore(engine)
    claude_note = store.get(EMPTY, "claude")
    assert (claude_note.kind, claude_note.title) == ("topic", "Project notes")
    assert claude_note.summary == f"{PROJECT_NAMES[0]} is a daily puzzle app; see [[ads]]."
    ads = store.get(EMPTY, "ads")
    assert ads.confirmed_revision == 1  # the import's revision is unconfirmed, on top of the owner's
    assert store.history(EMPTY, "ads", limit=1)[0].base_revision == 1
    assert slug_for("Ünïcode Notes!") == "unicode-notes"
    assert slug_for("index") == "index-note"
    assert slug_for("???") == "note"


# --- memory_import ------------------------------------------------------------------------------------------

WRITER = Caller("tok-notes", ("read", "memory"), (EMPTY,))
READER = Caller("tok-read", ("read",), None)


def test_memory_import_tool_scope_size_and_review_policy(tmp_path: Path) -> None:
    engine = _engine(tmp_path)
    tools = MemoryWriteToolService(lambda: engine, clock=lambda: NOW)
    files = [
        {"path": "store-listing.md", "content": _topic("Store listing", "How the store listing leads", GOOD)},
        {
            "path": "decisions.md",
            "content": "# Decisions\n\n## 2026-12-01: annual plan only\n\nThe weekly plan was dropped.\n",
        },
    ]
    with pytest.raises(Exception, match="memory"):
        tools.import_(READER, None, EMPTY, files, True)
    with pytest.raises(ReadError, match="per project"):
        tools.import_(WRITER, None, "portfolio", files, True)
    with pytest.raises(ReadError, match="unknown project"):
        tools.import_(WRITER, None, PROJECT, files, True)
    with pytest.raises(MemoryImportError, match="200,000 B"):
        tools.import_(WRITER, None, EMPTY, [{"path": "big.md", "content": "a" * 200_001}], True)

    dry = tools.import_(WRITER, None, EMPTY, files, True)
    assert dry.provenance.startswith(f"provenance: dry run of a memory import into {EMPTY}")
    assert _state(engine, EMPTY) == ((), 0, 0)
    assert (dry.accepted, dry.refused, dry.skipped) == (2, 0, 0)

    done = tools.import_(WRITER, None, EMPTY, files, False)
    rows = {r.path: r for r in done.rows}
    assert rows["store-listing.md"].outcome == "create"
    assert not rows["store-listing.md"].held
    assert rows["decisions.md"].held  # REVIEW_POLICY holds an agent's decisions note for the owner
    assert done.panel_page == f"/projects/{EMPTY}/memory"
    store = MemoryStore(engine)
    assert [n.slug for n in store.list(EMPTY)] == ["store-listing"]
    assert [p.slug for p in store.pending_proposals(EMPTY)] == ["decisions"]
    last = store.history(EMPTY, "store-listing", limit=1)[0]
    assert (last.author_kind, last.actor) == ("import", "tok-notes")


# --- the panel route ----------------------------------------------------------------------------------------

PASSWORD = "correct horse battery staple"  # noqa: S105 - a test password
PUZZLE = ADS_PROJECT_ID


@pytest.fixture
def site(data_dir: Path, tmp_path: Path) -> Iterator[TestClient]:
    with TestClient(create_app(master_key_path=tmp_path / "secrets" / "mia_master_key")) as client:
        assert (
            client.post(
                "/api/auth/setup", json={"password": PASSWORD, "code": setup_code(client)}
            ).status_code
            == 201
        )
        write_demo(data_dir, ProjectStore(client.app.state.state_engine), end=date(2025, 10, 31), months=1)  # type: ignore[attr-defined]
        yield client


def _csrf(client: TestClient) -> dict[str, str]:
    token = client.cookies.get(SESSION_COOKIE)
    assert token is not None
    return {CSRF_HEADER: csrf_token(token), "Content-Type": "application/zip"}


def test_the_panel_imports_a_zip_after_a_dry_run(site: TestClient) -> None:
    url = f"/api/projects/{PUZZLE}/memory/import"
    exported = site.get(f"/api/projects/{PUZZLE}/memory/export").content
    engine = site.app.state.state_engine  # type: ignore[attr-defined]
    before = _state(engine, PUZZLE)
    same = site.post(url, content=exported, params={"dry_run": "false"}, headers=_csrf(site))
    assert same.status_code == 200, same.text
    assert {r["outcome"] for r in same.json()["rows"]} == {"skip"}
    assert _state(engine, PUZZLE) == before  # the project's own export: zero changes

    data = _zip(
        [
            ("store-listing.md", _topic("Store listing", "How the store listing leads", GOOD)),
            ("../x.md", GOOD),
        ]
    )
    dry = site.post(url, content=data, params={"dry_run": "true"}, headers=_csrf(site))
    assert dry.status_code == 200, dry.text
    report = dry.json()
    assert report["dry_run"] is True
    assert (report["accepted"], report["refused"]) == (1, 1)
    assert _state(engine, PUZZLE) == before
    applied = site.post(url, content=data, params={"dry_run": "false"}, headers=_csrf(site)).json()
    assert applied["accepted"] == 1
    note = MemoryStore(engine).get(PUZZLE, "store-listing")
    assert note.confirmed_revision is None
    with engine.connect() as conn:
        actor = conn.execute(
            select(memory_revisions.c.author_kind).where(memory_revisions.c.slug == "store-listing")
        ).scalar_one()
    assert actor == "import"

    refused = site.post(url, content=b"x" * (MAX_ZIP_BYTES + 1), headers=_csrf(site))
    assert refused.status_code == 413
    assert refused.json()["detail"]["code"] == "memory_import"
    assert site.post(url, content=b"not a zip", headers=_csrf(site)).status_code == 422
    assert (
        site.post("/api/projects/prj-nope/memory/import", content=data, headers=_csrf(site)).status_code
        == 404
    )
    no_csrf = {"Content-Type": "application/zip"}
    assert site.post(url, content=data, headers=no_csrf).status_code == 403


# --- P19 review r1 regressions ------------------------------------------------------------------------------


_SUMMARIES = {
    "Pricing": "Which plan leads and what each plan costs per market",
    "Paywall": "How the purchase screen looks on the first launch",
    "Rate": "A scratch note an agent keeps rewriting",
}


def _note(title: str, body: str) -> NoteContent:
    return NoteContent(kind="topic", title=title, summary=_SUMMARIES[title], body=body)


def test_mutually_linked_notes_round_trip_into_an_empty_project(tmp_path: Path) -> None:
    # P19-R0-7: A links to B and B links to A; each import pass used to wait for the other and refuse both
    engine = _engine(tmp_path)
    service = MemoryService(engine)
    service.create(
        PROJECT, "pricing", _note("Pricing", "# Pricing\n\nThe annual plan leads.\n"), OWNER, now=NOW
    )
    service.create(
        PROJECT,
        "paywall",
        _note("Paywall", "# Paywall\n\nIt shows the plans of [[pricing]].\n"),
        OWNER,
        now=NOW,
    )
    service.update(
        PROJECT,
        "pricing",
        _note("Pricing", "# Pricing\n\nThe annual plan leads; see [[paywall]].\n"),
        base_revision=1,
        meta=OWNER,
        now=NOW,
    )
    files = [f for f in _exported(engine) if f.path in ("pricing.md", "paywall.md")]
    assert len(files) == 2

    dry = import_files(service, EMPTY, files, IMPORT, now=NOW, dry_run=True)
    assert [(r.path, r.outcome) for r in dry.rows] == [("paywall.md", "create"), ("pricing.md", "create")], (
        dry
    )
    assert _state(engine, EMPTY) == ((), 0, 0)
    done = import_files(service, EMPTY, files, IMPORT, now=NOW, dry_run=False)
    assert [(r.path, r.outcome) for r in done.rows] == [("paywall.md", "create"), ("pricing.md", "create")], (
        done
    )
    store = MemoryStore(engine)
    assert store.get(EMPTY, "pricing").links == ("paywall",)
    assert store.get(EMPTY, "paywall").links == ("pricing",)

    # a cycle partner that is refused for its own reason takes the link back: the other is refused too
    broken = [
        ImportFile("a.md", _topic("Alpha", "Alpha links the beta note", "# Alpha\n\nSee [[b]].\n")),
        ImportFile("b.md", _topic("Beta", "Beta links the alpha note", "# Beta\n\nSee [[a]]. <b>x</b>\n")),
        ImportFile("c.md", _topic("Gamma", "Gamma links no note at all", "# Gamma\n\nPlain.\n")),
    ]
    report = import_files(service, OTHER, broken, IMPORT, now=NOW, dry_run=False)
    assert [(r.path, r.outcome, r.rule) for r in report.rows] == [
        ("a.md", "refuse", "memory_link"),
        ("b.md", "refuse", "memory_markdown"),
        ("c.md", "create", None),
    ], report
    assert [n.slug for n in store.list(OTHER)] == ["c"]


def test_a_rolled_back_cycle_note_frees_the_room_a_valid_cycle_needs(tmp_path: Path) -> None:
    # P19-R1-2: A links B, B links a missing note, C and D link each other, with room for two notes. The
    # cycle pass wrote A and C, D hit the note limit, and the rollback kept D's budget refusal and C's
    # missing link: C and D were refused though they fit together once A is gone.
    engine = _engine(tmp_path)
    service = MemoryService(engine)
    for i in range(MAX_ACTIVE_NOTES - 2):
        filler = NoteContent(
            kind="topic",
            title=f"Filler{i}",
            summary=f"Holder{i} keeps the slot{i} taken",
            body=f"# F\n\nSlot{i}.\n",
        )
        service.create(EMPTY, f"filler-{i}", filler, OWNER, now=NOW)
    files = [
        ImportFile("a.md", _topic("Alpha", "Alpha points at beta", "# Alpha\n\nSee [[b]].\n")),
        ImportFile("b.md", _topic("Beta", "Beta points at nothing", "# Beta\n\nSee [[zeta]].\n")),
        ImportFile(
            "c.md", _topic("Gamma", "How the onboarding screens explain trials", "# Gamma\n\nSee [[d]].\n")
        ),
        ImportFile(
            "d.md", _topic("Delta", "Which store countries get localized copy", "# Delta\n\nSee [[c]].\n")
        ),
    ]
    for dry_run in (True, False):
        report = import_files(service, EMPTY, files, IMPORT, now=NOW, dry_run=dry_run)
        assert [(r.path, r.outcome, r.rule) for r in report.rows] == [
            ("a.md", "refuse", "memory_link"),
            ("b.md", "refuse", "memory_link"),
            ("c.md", "create", None),
            ("d.md", "create", None),
        ], report
    store = MemoryStore(engine)
    assert store.get(EMPTY, "c").links == ("d",)
    assert store.get(EMPTY, "d").links == ("c",)
    assert len(store.list(EMPTY)) == MAX_ACTIVE_NOTES


def test_a_cycle_import_refuses_an_active_note_linking_an_archived_one(tmp_path: Path) -> None:
    # P19.13: active A and archived Z link each other. The cycle pass let A's link to Z through as "coming"
    # and its final check only asked that Z exist, so both landed although a write refuses an active note's
    # link to an archived one. Two archived notes may still link each other.
    engine = _engine(tmp_path)
    service = MemoryService(engine)
    files = [
        ImportFile("a.md", _topic("Alpha", "Alpha points at the zeta note", "# Alpha\n\nSee [[z]].\n")),
        ImportFile(
            "archive/y.md", _topic("Ypsilon", "Ypsilon points at the zeta note", "# Ypsilon\n\nSee [[z]].\n")
        ),
        ImportFile(
            "archive/z.md", _topic("Zeta", "Zeta points at alpha and ypsilon", "# Zeta\n\n[[a]] [[y]].\n")
        ),
    ]
    for dry_run in (True, False):
        report = import_files(service, EMPTY, files, IMPORT, now=NOW, dry_run=dry_run)
        assert [(r.path, r.outcome, r.rule) for r in report.rows] == [
            ("a.md", "refuse", "memory_link"),
            ("archive/y.md", "refuse", "memory_link"),
            ("archive/z.md", "refuse", "memory_link"),
        ], report
        assert "[[z]] is archived" in (report.rows[0].message or ""), report
    assert MemoryStore(engine).list(EMPTY, include_archived=True) == []

    archived = [f for f in files if f.path.startswith("archive/")]
    archived[1] = ImportFile(
        "archive/z.md", _topic("Zeta", "Zeta points back at ypsilon", "# Zeta\n\nSee [[y]].\n")
    )
    report = import_files(service, EMPTY, archived, IMPORT, now=NOW, dry_run=False)
    assert [(r.path, r.outcome) for r in report.rows] == [
        ("archive/y.md", "create"),
        ("archive/z.md", "create"),
    ]
    store = MemoryStore(engine)
    assert [(n.slug, n.status, n.links) for n in store.list(EMPTY, include_archived=True)] == [
        ("y", "archived", ("z",)),
        ("z", "archived", ("y",)),
    ]


def test_a_permanent_size_refusal_does_not_discard_a_valid_cycle(tmp_path: Path) -> None:
    # P19.14: with room for two notes, A and B link each other, C and D link each other and B's body is
    # 4,001 B. The cycle pass wrote A and C, B broke the body limit and D the note limit; both refusals
    # counted as retriable, so the fallback refused all four although C and D fit together.
    engine = _engine(tmp_path)
    service = MemoryService(engine)
    for i in range(MAX_ACTIVE_NOTES - 2):
        filler = NoteContent(
            kind="topic",
            title=f"Filler{i}",
            summary=f"Holder{i} keeps the slot{i} taken",
            body=f"# F\n\nSlot{i}.\n",
        )
        service.create(EMPTY, f"filler-{i}", filler, OWNER, now=NOW)
    head = "# Beta\n\nSee [[a]].\n"
    line = "x" * 99 + "\n"
    rest = MAX_NOTE_BODY_BYTES + 1 - len(head)
    big = head + line * (rest // len(line)) + "y" * (rest % len(line))
    assert len(big.encode("utf-8")) == MAX_NOTE_BODY_BYTES + 1
    files = [
        ImportFile("a.md", _topic("Alpha", "Alpha points at beta", "# Alpha\n\nSee [[b]].\n")),
        ImportFile("b.md", _topic("Beta", "Beta points back at alpha", big)),
        ImportFile(
            "c.md", _topic("Gamma", "How the onboarding screens explain trials", "# Gamma\n\nSee [[d]].\n")
        ),
        ImportFile(
            "d.md", _topic("Delta", "Which store countries get localized copy", "# Delta\n\nSee [[c]].\n")
        ),
    ]
    for dry_run in (True, False):
        report = import_files(service, EMPTY, files, IMPORT, now=NOW, dry_run=dry_run)
        assert [(r.path, r.outcome, r.rule) for r in report.rows] == [
            ("a.md", "refuse", "memory_link"),
            ("b.md", "refuse", "memory_budget"),
            ("c.md", "create", None),
            ("d.md", "create", None),
        ], report
    store = MemoryStore(engine)
    assert store.get(EMPTY, "c").links == ("d",)
    assert store.get(EMPTY, "d").links == ("c",)
    assert len(store.list(EMPTY)) == MAX_ACTIVE_NOTES


def test_a_malformed_frontmatter_date_refuses_only_its_file(tmp_path: Path) -> None:
    # P19-R0-5: a quoted verified_at 'unknown' raised ValueError outside the per-file refusal, aborting all
    engine = _engine(tmp_path)
    service = MemoryService(engine)
    bad = '---\nkind: topic\nverified_at: "unknown"\n---\n# Pricing\n\nThe annual plan leads the paywall.\n'
    files = [
        ImportFile("pricing.md", bad),
        ImportFile("store-listing.md", _topic("Store listing", "How the store listing leads", GOOD)),
    ]
    for dry_run in (True, False):
        report = import_files(service, EMPTY, files, IMPORT, now=NOW, dry_run=dry_run)
        rows = {r.path: r for r in report.rows}
        assert (rows["pricing.md"].outcome, rows["pricing.md"].rule) == ("refuse", "memory_import")
        assert "verified_at" in (rows["pricing.md"].message or "")
        assert rows["store-listing.md"].outcome == "create"
    assert [n.slug for n in MemoryStore(engine).list(EMPTY)] == ["store-listing"]
    for key in ("review_by", "as_of"):
        odd = f'---\nkind: topic\n{key}: "2026-02-30"\n---\n# Odd\n\nA note with an impossible date.\n'
        report = import_files(service, OTHER, [ImportFile("odd.md", odd)], IMPORT, now=NOW, dry_run=True)
        assert (report.rows[0].outcome, report.rows[0].rule) == ("refuse", "memory_import"), key


def test_an_invalid_unquoted_frontmatter_date_refuses_only_its_file(tmp_path: Path) -> None:
    # P19.12: an unquoted `verified_at: 2026-02-30` made PyYAML raise ValueError while building the date,
    # outside the per-file refusal, so the preview returned no report and Apply imported neither file
    engine = _engine(tmp_path)
    service = MemoryService(engine)
    bad = "---\nkind: topic\nverified_at: 2026-02-30\n---\n# Pricing\n\nThe annual plan leads the paywall.\n"
    files = [
        ImportFile("pricing.md", bad),
        ImportFile("store-listing.md", _topic("Store listing", "How the store listing leads", GOOD)),
    ]
    for dry_run in (True, False):
        report = import_files(service, EMPTY, files, IMPORT, now=NOW, dry_run=dry_run)
        rows = {r.path: r for r in report.rows}
        assert (rows["pricing.md"].outcome, rows["pricing.md"].rule) == ("refuse", "memory_import")
        assert "verified_at" in (rows["pricing.md"].message or "")
        assert "2026-02-30" in (rows["pricing.md"].message or "")
        assert rows["store-listing.md"].outcome == "create"
    assert [n.slug for n in MemoryStore(engine).list(EMPTY)] == ["store-listing"]
    impossible = (("review_by", "2026-13-01"), ("as_of", "2025-02-29"), ("verified_at", "2026-04-31 10:00"))
    for key, value in impossible:
        odd = f"---\nkind: topic\n{key}: {value}\n---\n# Odd\n\nA note with an impossible date.\n"
        report = import_files(service, OTHER, [ImportFile("odd.md", odd)], IMPORT, now=NOW, dry_run=True)
        assert (report.rows[0].outcome, report.rows[0].rule) == ("refuse", "memory_import"), key
        assert key in (report.rows[0].message or ""), key
    # a valid unquoted date and date-time still import as before
    fine = "---\nkind: topic\nverified_at: 2024-02-29\nreview_by: 2026-03-01 09:30:00\n---\n# Fine\n\nNote.\n"
    report = import_files(service, OTHER, [ImportFile("fine.md", fine)], IMPORT, now=NOW, dry_run=True)
    assert report.rows[0].outcome == "create", report.rows[0]


def test_an_agents_import_counts_against_its_hourly_write_limit(tmp_path: Path) -> None:
    # P19-R0-6: memory_import wrote as author_kind import and never checked or counted the token's writes
    engine = _engine(tmp_path)
    service = MemoryService(engine)
    tools = MemoryWriteToolService(lambda: engine, clock=lambda: NOW)
    agent = WriteMeta(author_kind="agent", actor=WRITER.token_id, reason="session", sources=("chat",))
    start = NOW - timedelta(minutes=30)
    service.create(EMPTY, "rate", _note("Rate", "# Rate\n\nVersion 0.\n"), agent, now=start)
    for i in range(1, 59):
        body = f"# Rate\n\nVersion {i}.\n"
        service.update(EMPTY, "rate", _note("Rate", body), base_revision=i, meta=agent, now=start)
    files = [
        {"path": "store-listing.md", "content": _topic("Store listing", "How the store listing leads", GOOD)},
        {
            "path": "pricing.md",
            "content": _topic("Pricing", "Which plan the paywall leads with", "# P\n\nAnnual.\n"),
        },
    ]
    done = tools.import_(WRITER, None, EMPTY, files, False)  # writes 60 and 61 of the token
    rows = {r.path: r for r in done.rows}
    assert rows["pricing.md"].outcome == "create"
    assert (rows["store-listing.md"].outcome, rows["store-listing.md"].rule) == ("refuse", "memory_budget")
    # the import's write counts: the token's next ordinary write is the 61st
    with pytest.raises(Exception, match="within an hour"):
        service.update(
            EMPTY, "rate", _note("Rate", "# Rate\n\nLate.\n"), base_revision=59, meta=agent, now=NOW
        )
    # a person's panel import is not an agent write and is never limited
    person = import_files(
        service, EMPTY, [ImportFile("store-listing.md", files[0]["content"])], IMPORT, now=NOW, dry_run=False
    )
    assert person.rows[0].outcome == "create"


def test_a_topic_named_readme_survives_an_export_round_trip(tmp_path: Path) -> None:
    # P19.09: the generated `README.md` is skipped, but the topic `readme` exports as `readme.md` and must
    # come back; the check used to match the name case-insensitively and dropped the topic
    engine = _engine(tmp_path)
    service = MemoryService(engine)
    body = "# Readme\n\nThe store readme leads with the daily puzzle.\n"
    service.create(
        PROJECT,
        "readme",
        NoteContent(kind="topic", title="Readme", summary="What the store readme of the app says", body=body),
        OWNER,
        now=NOW,
    )
    files = _exported(engine)
    assert {"README.md", "readme.md"} <= {f.path for f in files}

    done = import_files(service, EMPTY, files, IMPORT, now=NOW, dry_run=False)
    outcomes = {r.path: r.outcome for r in done.rows}
    assert outcomes["README.md"] == "skip"
    assert outcomes["readme.md"] == "create", done
    assert MemoryStore(engine).get(EMPTY, "readme").body == body


# --- P19.11: an unreadable member is one refused file -------------------------------------------------------


def _unreadable_zip() -> bytes:
    """A zip with a readable note and three members zipfile cannot read: an encrypted one (no password),
    one with a compression method zipfile does not support, and one whose data fails its CRC."""
    good = _topic("Store listing", "How the store listing leads", GOOD).encode("utf-8")
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_STORED) as archive:
        archive.writestr(zipfile.ZipInfo("store-listing.md", date_time=(2026, 1, 1, 0, 0, 0)), good)
        archive.writestr(
            zipfile.ZipInfo("locked.md", date_time=(2026, 1, 1, 0, 0, 0)),
            b"# Locked\n\nA note behind a password.\n",
        )
        archive.writestr(zipfile.ZipInfo("odd.md", date_time=(2026, 1, 1, 0, 0, 0)), b"# Odd\n\nbody\n")
        archive.writestr(zipfile.ZipInfo("broken.md", date_time=(2026, 1, 1, 0, 0, 0)), b"# Broken\n\nAAAA\n")
    data = bytearray(buffer.getvalue())
    for info in zipfile.ZipFile(io.BytesIO(bytes(data))).infolist():
        if (
            info.filename == "locked.md"
        ):  # the encrypted flag: opening it without a password raises RuntimeError
            for offset in (info.header_offset + 6, data.rfind(b"locked.md") - 46 + 8):
                data[offset] |= 0x1
        if info.filename == "odd.md":  # compression method 99 (AES), unsupported by zipfile
            for offset in (info.header_offset + 8, data.rfind(b"odd.md") - 46 + 10):
                data[offset : offset + 2] = (99).to_bytes(2, "little")
        if info.filename == "broken.md":  # flip a data byte: the CRC check fails on read
            start = info.header_offset + 30 + len(b"broken.md")
            data[start + 12] ^= 0xFF
    return bytes(data)


def test_unreadable_zip_members_are_refused_one_by_one() -> None:
    files, refused = files_from_zip(_unreadable_zip())
    assert [f.path for f in files] == ["store-listing.md"]
    assert [(r.path, r.outcome, r.rule) for r in refused] == [
        ("locked.md", "refuse", "memory_import"),
        ("odd.md", "refuse", "memory_import"),
        ("broken.md", "refuse", "memory_import"),
    ]
    assert all((r.message or "").startswith("memory_import: ") for r in refused)
    assert "password" in (refused[0].message or "")


def test_the_panel_previews_a_zip_with_an_encrypted_member(site: TestClient) -> None:
    url = f"/api/projects/{PUZZLE}/memory/import"
    dry = site.post(url, content=_unreadable_zip(), params={"dry_run": "true"}, headers=_csrf(site))
    assert dry.status_code == 200, dry.text
    report = dry.json()
    assert (report["accepted"], report["refused"]) == (1, 3)
    rows = {r["path"]: r["outcome"] for r in report["rows"]}
    assert rows == {
        "store-listing.md": "create",
        "locked.md": "refuse",
        "odd.md": "refuse",
        "broken.md": "refuse",
    }


# --- P19.15: a damaged bzip2 or LZMA member is one refused file ---------------------------------------------


def _damaged_compressed_zip(compression: int) -> bytes:
    """A zip with a readable stored note and one member compressed with ``compression`` whose packed
    payload is overwritten with garbage after its first 9 bytes (the bzip2 stream header, or zipfile's LZMA
    header and properties), so the decompressor itself fails: ``OSError`` (bzip2), ``LZMAError`` (LZMA)."""
    good = _topic("Store listing", "How the store listing leads", GOOD).encode("utf-8")
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr(
            zipfile.ZipInfo("store-listing.md", date_time=(2026, 1, 1, 0, 0, 0)),
            good,
            compress_type=zipfile.ZIP_STORED,
        )
        archive.writestr(
            zipfile.ZipInfo("damaged.md", date_time=(2026, 1, 1, 0, 0, 0)),
            b"# Damaged\n\n" + b"A compressed note whose packed bytes are damaged.\n" * 20,
            compress_type=compression,
        )
    data = bytearray(buffer.getvalue())
    info = zipfile.ZipFile(io.BytesIO(bytes(data))).getinfo("damaged.md")
    start = info.header_offset + 30 + len(b"damaged.md") + 9
    data[start : start + info.compress_size - 9] = b"\xa5" * (info.compress_size - 9)
    return bytes(data)


@pytest.mark.parametrize("compression", [zipfile.ZIP_BZIP2, zipfile.ZIP_LZMA], ids=["bzip2", "lzma"])
def test_a_damaged_bzip2_or_lzma_member_is_refused_by_itself(compression: int) -> None:
    files, refused = files_from_zip(_damaged_compressed_zip(compression))
    assert [f.path for f in files] == ["store-listing.md"]
    assert [(r.path, r.outcome, r.rule) for r in refused] == [("damaged.md", "refuse", "memory_import")]
    assert (refused[0].message or "").startswith("memory_import: the file cannot be read from the zip")


@pytest.mark.parametrize("compression", [zipfile.ZIP_BZIP2, zipfile.ZIP_LZMA], ids=["bzip2", "lzma"])
def test_the_panel_previews_a_zip_with_a_damaged_bzip2_or_lzma_member(
    site: TestClient, compression: int
) -> None:
    url = f"/api/projects/{PUZZLE}/memory/import"
    dry = site.post(
        url, content=_damaged_compressed_zip(compression), params={"dry_run": "true"}, headers=_csrf(site)
    )
    assert dry.status_code == 200, dry.text
    report = dry.json()
    assert (report["accepted"], report["refused"]) == (1, 1)
    assert {r["path"]: r["outcome"] for r in report["rows"]} == {
        "store-listing.md": "create",
        "damaged.md": "refuse",
    }
