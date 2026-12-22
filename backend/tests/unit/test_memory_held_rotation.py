# SPDX-License-Identifier: AGPL-3.0-only

"""Held runlog appends keep their rotated entries on approval (P19-R2-1, P19-R2-2; renamed in P19.16)."""

import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path

from mia.memory import budget
from mia.memory.service import ImportEntry, MemoryService
from mia.memory.store import WriteMeta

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


def _all_entries(service: MemoryService) -> list[str]:
    out: list[str] = []
    for n in service.store.list("proj-a", include_archived=True):
        if n.kind == "runlog":
            out.extend(line for line in n.body.split("\n") if line.startswith("- "))
    return out


def test_r2_1_approving_a_held_runlog_import_keeps_the_rotated_entry(tmp_path: Path) -> None:
    service = _service(tmp_path, review=False)
    november = datetime(2026, 11, 30, 18, 0, tzinfo=UTC)
    service.log("proj-a", "entry 0 in November", [], OWNER, now=november)
    for i in range(1, budget.MAX_RUNLOG_ENTRIES):
        service.log("proj-a", f"entry {i} in December", [], OWNER, now=NOW + timedelta(minutes=i))
    service.flag["on"] = True  # type: ignore[attr-defined]
    later = NOW + timedelta(hours=2)
    done = service.import_notes(
        "proj-a",
        [],
        [ImportEntry("runlog.md", 3, "- 2026-12-12 Claude Desktop: imported entry")],
        IMPORT,
        now=later,
        dry_run=False,
        agent=True,
    )
    proposal = next(d.proposal for d in done if d.proposal is not None)
    service.approve("proj-a", proposal.proposal_id, OWNER, now=later)
    entries = _all_entries(service)
    assert "- 2026-11-30 owner: entry 0 in November" in entries  # moved to its month page, not lost


def test_r2_2_approval_archives_a_rotated_occurrence_when_an_identical_line_remains(tmp_path: Path) -> None:
    service = _service(tmp_path, review=False)
    service.log("proj-a", "same text", [], OWNER, now=NOW)
    service.log("proj-a", "same text", [], OWNER, now=NOW + timedelta(minutes=1))
    for i in range(2, budget.MAX_RUNLOG_ENTRIES):
        service.log("proj-a", f"entry {i}", [], OWNER, now=NOW + timedelta(minutes=i))
    before = _all_entries(service)
    assert before.count("- 2026-12-12 owner: same text") == 2
    service.flag["on"] = True  # type: ignore[attr-defined]
    later = NOW + timedelta(hours=2)
    held = service.route_log("proj-a", "entry 20", [], AGENT, now=later)
    assert held.proposal is not None
    service.approve("proj-a", held.proposal.proposal_id, OWNER, now=later)
    after = _all_entries(service)
    assert after.count("- 2026-12-12 owner: same text") == 2  # one in runlog, one on runlog-2026-12
