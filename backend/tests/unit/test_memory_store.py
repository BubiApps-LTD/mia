# SPDX-License-Identifier: AGPL-3.0-only

"""P18.03: project memory lives in ``state.sqlite`` as notes with append-only revisions (ADR-0050).

- create -> update -> revert gives revisions 1, 2, 3, and revision 3 carries revision 1's content;
- every write names the revision it read (``base_revision``); a different current revision is refused with
  ``memory_conflict`` naming the current revision and its author;
- a direct UPDATE or DELETE on ``memory_revisions`` fails (append-only by trigger), except inside a project
  deletion or for a note named in ``memory_note_deletions``;
- full-text search finds a word of the current body and not one of a replaced body, only in its project;
- a database at the previous head (revision 0035) upgrades and keeps its rows.
"""

import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from alembic import command
from sqlalchemy import Engine

from mia.memory.store import (
    MemoryConflictError,
    MemoryExistsError,
    MemoryNotFoundError,
    MemoryStore,
    NoteContent,
    WriteMeta,
)
from mia.state import create_state_engine, open_state
from mia.state.migrations import _config

NOW = datetime(2026, 12, 12, 9, 0, tzinfo=UTC)
AGENT = WriteMeta(
    author_kind="agent",
    actor="token-a",
    client_name="Claude Desktop",
    reason="learned in chat",
    sources=("conversation",),
)
OWNER = WriteMeta(author_kind="owner", actor="panel-session-1", sources=("panel",))


def _content(
    body: str, *, title: str = "Ads", summary: str = "Ad networks, campaign naming and tests"
) -> NoteContent:
    return NoteContent(kind="ads", title=title, summary=summary, body=body)


def _state(tmp_path: Path) -> tuple[Path, Engine]:
    path = tmp_path / "state.sqlite"
    engine = open_state(path)
    with sqlite3.connect(path) as conn:
        for project in ("proj-a", "proj-b"):
            conn.execute(
                "INSERT INTO projects (project_id, name, aliases, created_at) VALUES (?, ?, '[]', ?)",
                (project, project, NOW.isoformat()),
            )
    return path, engine


def test_create_update_revert_gives_three_revisions(tmp_path: Path) -> None:
    _, engine = _state(tmp_path)
    store = MemoryStore(engine)

    first = store.create("proj-a", "ads", _content("We run Meta and Apple Ads."), AGENT, now=NOW)
    assert first.current_revision == 1
    second = store.update(
        "proj-a",
        "ads",
        _content("We run Meta only."),
        base_revision=1,
        meta=OWNER,
        now=NOW + timedelta(minutes=1),
    )
    assert second.current_revision == 2
    third = store.revert(
        "proj-a", "ads", to_revision=1, base_revision=2, meta=OWNER, now=NOW + timedelta(minutes=2)
    )
    assert third.current_revision == 3
    assert third.body == "We run Meta and Apple Ads."

    history = store.history("proj-a", "ads")
    assert [r.revision for r in history] == [3, 2, 1]  # newest first
    rev3, rev2, rev1 = history
    assert (rev3.kind, rev3.title, rev3.summary, rev3.body) == (
        rev1.kind,
        rev1.title,
        rev1.summary,
        rev1.body,
    )
    assert rev3.body != rev2.body
    assert (rev1.base_revision, rev2.base_revision, rev3.base_revision) == (None, 1, 2)
    assert rev3.action == "revert"
    assert rev3.reverted_from == 1
    assert (rev1.author_kind, rev1.client_name) == ("agent", "Claude Desktop")
    assert rev1.sources == ("conversation",)
    assert rev1.created_at == NOW.isoformat()
    assert store.get("proj-a", "ads").body == "We run Meta and Apple Ads."


def test_archive_and_restore_are_revisions(tmp_path: Path) -> None:
    _, engine = _state(tmp_path)
    store = MemoryStore(engine)
    store.create("proj-a", "ads", _content("Meta only."), OWNER, now=NOW)
    archived = store.archive("proj-a", "ads", base_revision=1, meta=OWNER, now=NOW)
    assert (archived.status, archived.current_revision) == ("archived", 2)
    assert [n.slug for n in store.list("proj-a")] == []
    assert [n.slug for n in store.list("proj-a", include_archived=True)] == ["ads"]
    restored = store.restore("proj-a", "ads", base_revision=2, meta=OWNER, now=NOW)
    assert (restored.status, restored.current_revision) == ("active", 3)
    assert [r.action for r in store.history("proj-a", "ads")] == ["restore", "archive", "create"]


def test_a_stale_base_revision_is_a_conflict(tmp_path: Path) -> None:
    _, engine = _state(tmp_path)
    store = MemoryStore(engine)
    store.create("proj-a", "ads", _content("v1"), OWNER, now=NOW)
    store.update("proj-a", "ads", _content("v2"), base_revision=1, meta=AGENT, now=NOW)

    with pytest.raises(MemoryConflictError) as caught:
        store.update("proj-a", "ads", _content("v2 from a stale read"), base_revision=1, meta=OWNER, now=NOW)
    assert caught.value.code == "memory_conflict"
    assert caught.value.current_revision == 2
    assert caught.value.author == "agent (Claude Desktop)"
    assert "revision 2" in str(caught.value)
    assert store.get("proj-a", "ads").body == "v2"  # nothing written
    assert len(store.history("proj-a", "ads")) == 2

    with pytest.raises(MemoryExistsError):
        store.create("proj-a", "ads", _content("again"), OWNER, now=NOW)
    with pytest.raises(MemoryNotFoundError):
        store.update("proj-a", "missing", _content("x"), base_revision=1, meta=OWNER, now=NOW)
    with pytest.raises(MemoryNotFoundError):  # another project's note is not visible (U-09)
        store.get("proj-b", "ads")


def test_an_agent_write_needs_a_reason(tmp_path: Path) -> None:
    _, engine = _state(tmp_path)
    store = MemoryStore(engine)
    with pytest.raises(ValueError, match="reason"):
        store.create("proj-a", "ads", _content("x"), WriteMeta(author_kind="agent", actor="token-a"), now=NOW)
    assert store.list("proj-a") == []


def test_revisions_are_append_only(tmp_path: Path) -> None:
    path, engine = _state(tmp_path)
    store = MemoryStore(engine)
    store.create("proj-a", "ads", _content("v1"), OWNER, now=NOW)
    with sqlite3.connect(path) as conn:
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            conn.execute("UPDATE memory_revisions SET body = 'rewritten'")
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            conn.execute("DELETE FROM memory_revisions")
    assert store.history("proj-a", "ads")[0].body == "v1"


def test_revisions_go_only_inside_a_project_or_note_deletion(tmp_path: Path) -> None:
    path, engine = _state(tmp_path)
    store = MemoryStore(engine)
    a = store.create("proj-a", "ads", _content("a"), OWNER, now=NOW)
    store.create("proj-b", "ads", _content("b"), OWNER, now=NOW)
    with sqlite3.connect(path) as conn:
        conn.execute("INSERT INTO project_deletions (project_id) VALUES ('proj-b')")
        conn.execute("DELETE FROM memory_revisions WHERE project_id = 'proj-b'")
        conn.execute("DELETE FROM project_deletions")
        conn.execute("INSERT INTO memory_note_deletions (note_id) VALUES (?)", (a.note_id,))
        conn.execute("DELETE FROM memory_revisions WHERE note_id = ?", (a.note_id,))
        conn.execute("DELETE FROM memory_note_deletions")
        assert conn.execute("SELECT COUNT(*) FROM memory_revisions").fetchone() == (0,)


def test_search_finds_the_current_body_only_in_its_project(tmp_path: Path) -> None:
    _, engine = _state(tmp_path)
    store = MemoryStore(engine)
    store.create("proj-a", "ads", _content("Campaigns use the prefix pinecone."), OWNER, now=NOW)
    store.create("proj-b", "ads", _content("Campaigns use the prefix walnut."), OWNER, now=NOW)
    assert [n.slug for n in store.search("proj-a", "pinecone")] == ["ads"]

    store.update(
        "proj-a", "ads", _content("Campaigns use the prefix juniper."), base_revision=1, meta=OWNER, now=NOW
    )
    assert store.search("proj-a", "pinecone") == []  # the replaced body is gone from the index
    assert [n.slug for n in store.search("proj-a", "juniper")] == ["ads"]
    assert store.search("proj-a", "walnut") == []  # another project's note (U-09)
    assert [n.slug for n in store.search("proj-a", "naming")] == ["ads"]  # summary is indexed
    assert store.search("proj-a", '" OR body:* NEAR(') == []  # query text is data, never FTS syntax

    store.archive("proj-a", "ads", base_revision=2, meta=OWNER, now=NOW)
    assert store.search("proj-a", "juniper") == []
    assert [n.slug for n in store.search("proj-a", "juniper", include_archived=True)] == ["ads"]


def test_a_proposal_is_held_apart_from_the_note(tmp_path: Path) -> None:
    _, engine = _state(tmp_path)
    store = MemoryStore(engine)
    store.create(
        "proj-a",
        "decisions",
        NoteContent("decisions", "Decisions", "Dated owner decisions here", "x"),
        OWNER,
        now=NOW,
    )
    proposal = store.propose(
        "proj-a",
        "decisions",
        NoteContent("decisions", "Decisions", "Dated owner decisions here", "y"),
        action="update",
        base_revision=1,
        meta=AGENT,
        now=NOW,
    )
    pending = store.pending_proposals("proj-a")
    assert [(p.proposal_id, p.proposal_status, p.body) for p in pending] == [
        (proposal.proposal_id, "pending", "y")
    ]
    assert store.pending_proposals("proj-b") == []
    assert store.get("proj-a", "decisions").body == "x"  # a held write changes nothing an agent reads


def test_a_database_at_the_previous_head_upgrades(tmp_path: Path) -> None:
    path = tmp_path / "state.sqlite"
    old = create_state_engine(path)
    with old.connect() as conn:
        command.upgrade(_config(conn), "0035")
    old.dispose()
    with sqlite3.connect(path) as conn:
        assert conn.execute("SELECT name FROM sqlite_master WHERE name LIKE 'memory%'").fetchall() == []
        conn.execute(
            "INSERT INTO projects (project_id, name, aliases, created_at) VALUES ('proj-a', 'A', '[]', ?)",
            (NOW.isoformat(),),
        )

    engine = open_state(path)
    store = MemoryStore(engine)
    store.create("proj-a", "ads", _content("after the upgrade"), OWNER, now=NOW)
    assert store.get("proj-a", "ads").current_revision == 1
    with sqlite3.connect(path) as check:
        assert check.execute("SELECT name FROM projects").fetchall() == [("A",)]
