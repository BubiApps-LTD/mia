# SPDX-License-Identifier: AGPL-3.0-only

"""The owner's approval of a held agent write (P19.04, P19 review r1, P19.17) applies exactly what was held.

With **Review every agent write** on, every agent write becomes a proposal. Approving it must leave the
project as the write would have, had it not been held:

- a held runlog append that rotated the oldest entry out moves that entry to its month page;
- a held import of an archived file lands archived, outside the active-note quota;
- a held near-duplicate that named the similar note in ``distinct_from`` with a reason is approved;
- a held ``verified: true`` edit keeps the verification date and review deadline it was held with;
- an approved held write counts once against the agent's write rate, at its submission (P19.18).
"""

import sqlite3
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from mia.memory import budget
from mia.memory.budget import MemoryBudgetError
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


def _full_runlog_with_held_append(service: MemoryService) -> tuple[str, datetime]:
    """A runlog of MAX_RUNLOG_ENTRIES entries (the oldest from November) and a held agent append that
    rotates that oldest entry out; returns the proposal id and the time it was held."""
    november = datetime(2026, 11, 30, 18, 0, tzinfo=UTC)
    service.log("proj-a", "entry 0 in November", [], OWNER, now=november)
    for i in range(1, budget.MAX_RUNLOG_ENTRIES):
        service.log("proj-a", f"entry {i} in December", [], OWNER, now=NOW + timedelta(minutes=i))
    service.flag["on"] = True  # type: ignore[attr-defined]
    later = NOW + timedelta(hours=2)
    held = service.route_log("proj-a", "entry 20 in December", [], AGENT, now=later)
    assert held.proposal is not None
    return held.proposal.proposal_id, later


def test_edit_and_approve_of_a_held_runlog_append_still_rotates_the_oldest_entry(tmp_path: Path) -> None:
    service = _service(tmp_path, review=False)
    proposal_id, later = _full_runlog_with_held_append(service)
    proposal = next(p for p in service.store.pending_proposals("proj-a") if p.proposal_id == proposal_id)
    edited = replace(proposal.content, title="Runlog of the project")

    service.approve("proj-a", proposal_id, OWNER, now=later, content=edited)
    runlog = service.store.get("proj-a", "runlog")
    assert runlog.title == "Runlog of the project"
    assert "- 2026-11-30 owner: entry 0 in November" not in budget.runlog_entries(runlog.body)
    month = service.store.get("proj-a", "runlog-2026-11")
    assert "- 2026-11-30 owner: entry 0 in November" in month.body.split("\n")


def test_approving_a_held_runlog_correction_archives_nothing(tmp_path: Path) -> None:
    service = _service(tmp_path, review=False)
    service.log("proj-a", "first entry", [], OWNER, now=NOW)
    service.log("proj-a", "second entry with a typo", [], OWNER, now=NOW + timedelta(minutes=1))
    runlog = service.store.get("proj-a", "runlog")
    service.flag["on"] = True  # type: ignore[attr-defined]
    corrected = service.edited(
        "proj-a", "runlog", "with a typo", "without the typo", base_revision=runlog.current_revision
    )
    held = service.route_update(
        "proj-a", "runlog", corrected, base_revision=runlog.current_revision, meta=AGENT, now=NOW
    )
    assert held.proposal is not None

    service.approve("proj-a", held.proposal.proposal_id, OWNER, now=NOW)
    entries = budget.runlog_entries(service.store.get("proj-a", "runlog").body)
    assert entries == [
        "- 2026-12-12 owner: first entry",
        "- 2026-12-12 owner: second entry without the typo",
    ]
    slugs = [n.slug for n in service.store.list("proj-a", include_archived=True)]
    assert slugs == ["runlog"]  # no month page: the correction rotated nothing out


def test_a_held_create_stores_no_distinct_from_entry_that_names_no_note(tmp_path: Path) -> None:
    service = _service(tmp_path, review=True)
    pasted = "ghp_" + "Zx9" * 12  # a credential-shaped string pasted by mistake (not a real token)
    content = NoteContent(
        kind="topic", title="Store review notes", summary="What reviewers asked", body="Q&A."
    )
    held = service.route_create(
        "proj-a", "store-review", content, AGENT, now=NOW, distinct_from=[pasted, "no-such-note"]
    )
    assert held.proposal is not None
    assert held.proposal.distinct_from == ()
    with sqlite3.connect(tmp_path / "state.sqlite") as conn:
        stored = [row[0] for row in conn.execute("SELECT distinct_from FROM memory_proposals")]
    assert stored == [None]
    assert all(pasted not in (value or "") for value in stored)


def test_edit_and_approve_that_puts_back_one_of_two_identical_rotated_lines_keeps_it(tmp_path: Path) -> None:
    service = _service(tmp_path, review=False)
    service.log("proj-a", "same text", [], OWNER, now=NOW)
    service.log("proj-a", "same text", [], OWNER, now=NOW + timedelta(minutes=1))
    for i in range(2, budget.MAX_RUNLOG_ENTRIES):
        service.log("proj-a", f"entry {i}", [], OWNER, now=NOW + timedelta(minutes=i))
    service.flag["on"] = True  # type: ignore[attr-defined]
    later = NOW + timedelta(hours=2)
    held = service.route_log("proj-a", "entry 20", [], AGENT, now=later)
    assert held.proposal is not None
    body = held.proposal.content.body
    # the owner puts the rotated occurrence back in place of another entry (the runlog keeps 20 entries)
    restored = body.replace("- 2026-12-12 owner: entry 2\n", "- 2026-12-12 owner: same text\n", 1)
    edited = replace(held.proposal.content, body=restored)

    service.approve("proj-a", held.proposal.proposal_id, OWNER, now=later, content=edited)
    entries = budget.runlog_entries(service.store.get("proj-a", "runlog").body)
    assert entries.count("- 2026-12-12 owner: same text") == 2
    slugs = [n.slug for n in service.store.list("proj-a", include_archived=True)]
    assert "runlog-2026-12" not in slugs  # nothing left to archive: the owner kept both occurrences


def _stale_confirmed_note(service: MemoryService) -> int:
    """A topic note the owner wrote and confirmed in June 2026, stale by December (90-day review)."""
    june = datetime(2026, 6, 1, 9, 0, tzinfo=UTC)
    note = service.create(
        "proj-a",
        "meta-naming",
        NoteContent(
            kind="topic",
            title="Meta campaign naming",
            summary="How Meta campaigns are named",
            body="Scheme A.",
        ),
        OWNER,
        now=june,
    )
    confirmed = service.confirm("proj-a", "meta-naming", base_revision=note.current_revision, meta=OWNER)
    assert confirmed.verified_at == "2026-06-01"
    assert confirmed.review_by == "2026-08-30"
    return confirmed.current_revision


def test_approving_a_held_verified_edit_keeps_the_held_verification_date(tmp_path: Path) -> None:
    service = _service(tmp_path, review=False)
    base = _stale_confirmed_note(service)
    edited = NoteContent(
        kind="topic", title="Meta campaign naming", summary="How Meta campaigns are named", body="Scheme B."
    )
    held_at = datetime(2026, 12, 10, 9, 0, tzinfo=UTC)
    held = service.route_update(
        "proj-a", "meta-naming", edited, base_revision=base, meta=AGENT, now=held_at, verified=True
    )
    assert held.proposal is not None  # a confirmed note: the agent's edit is held
    assert held.proposal.content.verified_at == "2026-12-10"
    assert held.proposal.content.review_by == "2027-03-10"

    _, note = service.approve("proj-a", held.proposal.proposal_id, OWNER, now=NOW)
    assert note is not None
    assert note.body.strip() == "Scheme B."
    assert note.verified_at == "2026-12-10"
    assert note.review_by == "2027-03-10"


def test_approving_a_held_edit_without_verified_keeps_the_old_dates(tmp_path: Path) -> None:
    service = _service(tmp_path, review=False)
    base = _stale_confirmed_note(service)
    edited = NoteContent(
        kind="topic", title="Meta campaign naming", summary="How Meta campaigns are named", body="Scheme C."
    )
    held_at = datetime(2026, 12, 10, 9, 0, tzinfo=UTC)
    held = service.route_update("proj-a", "meta-naming", edited, base_revision=base, meta=AGENT, now=held_at)
    assert held.proposal is not None
    _, note = service.approve("proj-a", held.proposal.proposal_id, OWNER, now=NOW)
    assert note is not None
    assert note.verified_at == "2026-06-01"
    assert note.review_by == "2026-08-30"


def test_an_approved_held_write_counts_once_against_the_agent_write_rate(tmp_path: Path) -> None:
    service = _service(tmp_path, review=True)
    limit = budget.MAX_AGENT_WRITES_PER_HOUR  # 60
    held_writes = limit // 2  # 30
    service.create(
        "proj-a", "names", NoteContent("topic", "Names", "How things are named", "v0"), OWNER, now=NOW
    )
    for i in range(1, held_writes + 1):
        at = NOW + timedelta(seconds=i)
        note = service.store.get("proj-a", "names")
        content = NoteContent("topic", "Names", "How things are named", f"v{i}")
        held = service.route_update(
            "proj-a", "names", content, base_revision=note.current_revision, meta=AGENT, now=at
        )
        assert held.proposal is not None
        service.approve("proj-a", held.proposal.proposal_id, OWNER, now=at)
    assert service.store.get("proj-a", "names").current_revision == held_writes + 1

    # the 31st to the 60th submission in the same hour are accepted
    service.flag["on"] = False  # type: ignore[attr-defined]
    at = NOW + timedelta(minutes=10)
    service.route_create(
        "proj-a",
        "other",
        NoteContent("topic", "Other", "Release channels and their owners", "w31"),
        AGENT,
        now=at,
    )
    for n in range(held_writes + 2, limit + 1):
        service.route_update(
            "proj-a",
            "other",
            NoteContent("topic", "Other", "Release channels and their owners", f"w{n}"),
            base_revision=n - held_writes - 1,
            meta=AGENT,
            now=at,
        )
    assert service.store.get("proj-a", "other").current_revision == limit - held_writes

    # the 61st is refused
    with pytest.raises(MemoryBudgetError) as caught:
        service.route_update(
            "proj-a",
            "other",
            NoteContent("topic", "Other", "Release channels and their owners", "w61"),
            base_revision=limit - held_writes,
            meta=AGENT,
            now=at,
        )
    assert (caught.value.limit, caught.value.size) == (limit, limit + 1)
