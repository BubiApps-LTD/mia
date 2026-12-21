# SPDX-License-Identifier: AGPL-3.0-only

"""The owner's approval of a held agent write (P19.04, P19 review r1) applies exactly what was held.

With **Review every agent write** on, every agent write becomes a proposal. Approving it must leave the
project as the write would have, had it not been held:

- a held runlog append that rotated the oldest entry out moves that entry to its month page;
- a held import of an archived file lands archived, outside the active-note quota;
- a held near-duplicate that named the similar note in ``distinct_from`` with a reason is approved.
"""

import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path

from mia.memory import budget
from mia.memory.service import ImportNote, MemoryService
from mia.memory.store import NoteContent, WriteMeta

NOW = datetime(2026, 12, 12, 9, 0, tzinfo=UTC)
OWNER = WriteMeta(author_kind="owner", actor="panel-session-1", sources=("panel",))
IMPORT = WriteMeta(author_kind="import", actor="token-a", client_name="Claude Desktop", sources=("import",))
AGENT = WriteMeta(
    author_kind="agent",
    actor="token-a",
    client_name="Claude Desktop",
    reason="the owner described a second naming scheme",
    sources=("conversation",),
)


def _service(tmp_path: Path, *, review: bool) -> MemoryService:
    from mia.state import open_state

    path = tmp_path / "state.sqlite"
    engine = open_state(path)
    with sqlite3.connect(path) as conn:
        conn.execute(
            "INSERT INTO projects (project_id, name, aliases, created_at) VALUES ('proj-a', 'A', '[]', ?)",
            (NOW.isoformat(),),
        )
    flag = {"on": review}
    service = MemoryService(engine, review_every_write=lambda _project: flag["on"])
    service.flag = flag  # type: ignore[attr-defined]
    return service


def test_approving_a_held_runlog_append_rotates_the_oldest_entry_to_its_month(tmp_path: Path) -> None:
    service = _service(tmp_path, review=False)
    november = datetime(2026, 11, 30, 18, 0, tzinfo=UTC)
    service.log("proj-a", "entry 0 in November", [], OWNER, now=november)
    for i in range(1, budget.MAX_RUNLOG_ENTRIES):
        service.log("proj-a", f"entry {i} in December", [], OWNER, now=NOW + timedelta(minutes=i))
    assert len(budget.runlog_entries(service.store.get("proj-a", "runlog").body)) == budget.MAX_RUNLOG_ENTRIES

    service.flag["on"] = True  # type: ignore[attr-defined]
    later = NOW + timedelta(hours=2)
    held = service.route_log("proj-a", "entry 20 in December", [], AGENT, now=later)
    assert held.proposal is not None
    slugs = [n.slug for n in service.store.list("proj-a", include_archived=True)]
    assert "runlog-2026-11" not in slugs  # nothing moved while held

    service.approve("proj-a", held.proposal.proposal_id, OWNER, now=later)
    runlog = budget.runlog_entries(service.store.get("proj-a", "runlog").body)
    assert len(runlog) == budget.MAX_RUNLOG_ENTRIES
    assert runlog[-1] == "- 2026-12-12 Claude Desktop: entry 20 in December"
    assert "- 2026-11-30 owner: entry 0 in November" not in runlog
    month = service.store.get("proj-a", "runlog-2026-11")
    assert month.status == "archived"
    assert "- 2026-11-30 owner: entry 0 in November" in month.body.split("\n")


def test_approving_a_held_archived_import_lands_it_archived(tmp_path: Path) -> None:
    service = _service(tmp_path, review=True)
    legacy = NoteContent(
        kind="topic", title="Legacy pricing", summary="The 2024 price grid we replaced", body="Old prices."
    )
    done = service.import_notes(
        "proj-a",
        [ImportNote("archive/legacy.md", "legacy", legacy, status="archived")],
        [],
        IMPORT,
        now=NOW,
        dry_run=False,
        agent=True,
    )
    proposal = done[0].proposal
    assert proposal is not None
    assert proposal.status == "archived"

    _, note = service.approve("proj-a", proposal.proposal_id, OWNER, now=NOW)
    assert note is not None
    assert note.status == "archived"
    assert [n.slug for n in service.store.list("proj-a")] == []  # not in active memory
    assert [n.slug for n in service.store.list("proj-a", include_archived=True)] == ["legacy"]


def test_approving_a_held_near_duplicate_keeps_its_distinct_from(tmp_path: Path) -> None:
    service = _service(tmp_path, review=True)
    summary = "How Meta campaigns are named"
    service.create(
        "proj-a",
        "meta-ads-naming",
        NoteContent(kind="topic", title="Meta ads campaign naming", summary=summary, body="Scheme A."),
        OWNER,
        now=NOW,
    )
    near = NoteContent(kind="topic", title="Meta campaign naming for ads", summary=summary, body="Scheme B.")
    held = service.route_create(
        "proj-a", "meta-naming", near, AGENT, now=NOW, distinct_from=["meta-ads-naming"]
    )
    assert held.proposal is not None

    decided, note = service.approve("proj-a", held.proposal.proposal_id, OWNER, now=NOW)
    assert decided.proposal_status == "approved"
    assert note is not None
    assert note.slug == "meta-naming"
