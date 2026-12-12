# SPDX-License-Identifier: AGPL-3.0-only

"""memory:budget (ADR-0054, P18.05): no write by anyone makes project memory exceed its limits.

Every limit of ``mia.memory.budget`` is tried at limit - 1, limit and limit + 1 through the one write pipeline
``mia.memory.service.MemoryService`` (agent, owner, import and system writes alike): the first two are stored,
the third is refused with ``memory_budget`` (``memory_kind`` for a slug, which the kind check refuses first),
names the limit and the would-be size, says what to shorten, split, merge or archive, and changes nothing.

- sizes are UTF-8 bytes: a Turkish and a Japanese body are counted in bytes, not characters;
- a project with every limit full still gives a brief within 8,500 B (bounded by construction);
- the 61st agent write of one token to one project within an hour is refused;
- read answers page at 12,000 B; revisions keep the newest 50 per note and every one of the last 365 days;
- the limits table in ``docs/product/project-memory.md`` is generated from the constants.
"""

import sqlite3
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import Engine

from mia.memory import budget
from mia.memory.budget import MemoryBudgetError
from mia.memory.kinds import MemoryKindError
from mia.memory.service import MemoryService
from mia.memory.store import NoteContent, WriteMeta
from mia.state import open_state

NOW = datetime(2026, 12, 12, 9, 0, tzinfo=UTC)
REPO = Path(__file__).resolve().parents[3]
OWNER = WriteMeta(author_kind="owner", actor="panel-session-1", sources=("panel",))
IMPORT = WriteMeta(author_kind="import", actor="panel-session-1", sources=("panel",))
SYSTEM = WriteMeta(author_kind="system")
AGENT = WriteMeta(
    author_kind="agent",
    actor="token-a",
    client_name="Claude Desktop",
    reason="learned",
    sources=("conversation",),
)
SUMMARY = "A one line summary of the note"  # 30 B


def _service(tmp_path: Path) -> tuple[MemoryService, Engine]:
    path = tmp_path / "state.sqlite"
    engine = open_state(path)
    with sqlite3.connect(path) as conn:
        for project in ("proj-a", "proj-b"):
            conn.execute(
                "INSERT INTO projects (project_id, name, aliases, created_at) VALUES (?, ?, '[]', ?)",
                (project, project, NOW.isoformat()),
            )
    return MemoryService(engine), engine


def _fill(size: int, line: int = 100) -> str:
    """ASCII text of exactly ``size`` bytes in lines of at most ``line`` bytes (newlines included)."""
    lines, left = [], size
    while left > 0:
        take = min(line, left)
        lines.append("x" * (take - 1) + "\n" if take > 1 else "\n")
        left -= take
    return "".join(lines)


def _topic(body: str = "Facts.", *, title: str = "Topic", summary: str = SUMMARY) -> NoteContent:
    return NoteContent(kind="topic", title=title, summary=summary, body=body)


def _distinct(slug: str, body: str = "Facts.", *, summary_bytes: int = 30) -> NoteContent:
    """A topic whose title and summary share no word with another slug's (no near-duplicate, P18.09)."""
    token = slug.replace("-", "")
    return _topic(body, title=token, summary=(token + "summary").ljust(summary_bytes, "s"))


def _assert_refused(caught: pytest.ExceptionInfo[MemoryBudgetError], limit: int, size: int) -> None:
    err = caught.value
    assert err.code == "memory_budget"
    assert (err.limit, err.size) == (limit, size)
    assert str(err).startswith("memory_budget:")
    assert f"{limit:,}" in str(err)
    assert f"{size:,}" in str(err)


# --- note fields --------------------------------------------------------------------------------------------


@pytest.mark.parametrize("delta", [-1, 0, 1])
def test_slug_limit(tmp_path: Path, delta: int) -> None:
    service, _ = _service(tmp_path)
    slug = "a" * (budget.MAX_SLUG_BYTES + delta)
    assert len(slug.encode()) == budget.MAX_SLUG_BYTES + delta
    if delta <= 0:
        assert service.create("proj-a", slug, _topic(), OWNER, now=NOW).slug == slug
    else:
        with pytest.raises(MemoryKindError, match="40 bytes"):
            service.create("proj-a", slug, _topic(), OWNER, now=NOW)


@pytest.mark.parametrize("delta", [-1, 0, 1])
def test_title_limit(tmp_path: Path, delta: int) -> None:
    service, _ = _service(tmp_path)
    title = "\u015f" * 39 + "t" * (budget.MAX_TITLE_BYTES - 78 + delta)  # Turkish letters are 2 B each
    assert len(title.encode()) == budget.MAX_TITLE_BYTES + delta
    if delta <= 0:
        service.create("proj-a", "t", _topic(title=title), OWNER, now=NOW)
    else:
        with pytest.raises(MemoryBudgetError) as caught:
            service.create("proj-a", "t", _topic(title=title), OWNER, now=NOW)
        _assert_refused(caught, budget.MAX_TITLE_BYTES, budget.MAX_TITLE_BYTES + 1)
        assert "title" in str(caught.value)


@pytest.mark.parametrize(
    ("size", "ok"),
    [
        (budget.MIN_SUMMARY_BYTES - 1, False),
        (budget.MIN_SUMMARY_BYTES, True),
        (budget.MIN_SUMMARY_BYTES + 1, True),
        (budget.MAX_SUMMARY_BYTES - 1, True),
        (budget.MAX_SUMMARY_BYTES, True),
        (budget.MAX_SUMMARY_BYTES + 1, False),
    ],
)
def test_summary_limits(tmp_path: Path, size: int, ok: bool) -> None:
    service, _ = _service(tmp_path)
    summary = "s" * size
    if ok:
        service.create("proj-a", "t", _topic(summary=summary), OWNER, now=NOW)
    else:
        with pytest.raises(MemoryBudgetError) as caught:
            service.create("proj-a", "t", _topic(summary=summary), OWNER, now=NOW)
        limit = budget.MIN_SUMMARY_BYTES if size < budget.MIN_SUMMARY_BYTES else budget.MAX_SUMMARY_BYTES
        _assert_refused(caught, limit, size)


def test_summary_is_one_line(tmp_path: Path) -> None:
    service, _ = _service(tmp_path)
    with pytest.raises(MemoryBudgetError, match="one line"):
        service.create("proj-a", "t", _topic(summary="first line of it\nsecond line"), OWNER, now=NOW)


# --- bodies -------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("delta", [-1, 0, 1])
def test_topic_body_limit(tmp_path: Path, delta: int) -> None:
    service, _ = _service(tmp_path)
    size = budget.MAX_NOTE_BODY_BYTES + delta
    body = "# Topic\n\n## Facts\n" + _fill(size - 46) + "## Sources\n" + _fill(17)
    assert len(body.encode()) == size
    if delta <= 0:
        service.create("proj-a", "t", _topic(body), AGENT, now=NOW)
    else:
        with pytest.raises(MemoryBudgetError) as caught:
            service.create("proj-a", "t", _topic(body), AGENT, now=NOW)
        _assert_refused(caught, budget.MAX_NOTE_BODY_BYTES, size)
        message = str(caught.value)
        assert "split" in message
        assert "Facts" in message
        assert message.index("Facts") < message.index("Sources")


@pytest.mark.parametrize("delta", [-1, 0, 1])
def test_overview_body_limit(tmp_path: Path, delta: int) -> None:
    service, _ = _service(tmp_path)
    size = budget.MAX_OVERVIEW_BODY_BYTES + delta
    content = NoteContent(kind="overview", title="Overview", summary=SUMMARY, body=_fill(size))
    if delta <= 0:
        service.create("proj-a", "overview", content, OWNER, now=NOW)
    else:
        with pytest.raises(MemoryBudgetError) as caught:
            service.create("proj-a", "overview", content, OWNER, now=NOW)
        _assert_refused(caught, budget.MAX_OVERVIEW_BODY_BYTES, size)


def _runlog(entries: list[str]) -> NoteContent:
    return NoteContent(
        kind="runlog", title="Runlog", summary=SUMMARY, body="".join(f"- {e}\n" for e in entries)
    )


@pytest.mark.parametrize("delta", [-1, 0, 1])
def test_runlog_size_limit_exact(tmp_path: Path, delta: int) -> None:
    service, _ = _service(tmp_path)
    size = budget.MAX_RUNLOG_BODY_BYTES + delta
    # 20 entries; each line "- " + text + "\n"; 19 lines of 300 B and one line taking the rest
    entries = ["e" * 297] * 19 + ["e" * (size - 19 * 300 - 3)]
    content = _runlog(entries)
    assert len(content.body.encode()) == size
    assert len(entries) == budget.MAX_RUNLOG_ENTRIES
    if delta <= 0:
        service.create("proj-a", "runlog", content, SYSTEM, now=NOW)
    else:
        with pytest.raises(MemoryBudgetError) as caught:
            service.create("proj-a", "runlog", content, SYSTEM, now=NOW)
        _assert_refused(caught, budget.MAX_RUNLOG_BODY_BYTES, size)


@pytest.mark.parametrize("delta", [-1, 0, 1])
def test_runlog_entry_count_limit(tmp_path: Path, delta: int) -> None:
    service, _ = _service(tmp_path)
    count = budget.MAX_RUNLOG_ENTRIES + delta
    content = _runlog([f"2026-12-{i % 28 + 1:02d} Claude: entry {i}" for i in range(count)])
    if delta <= 0:
        service.create("proj-a", "runlog", content, SYSTEM, now=NOW)
    else:
        with pytest.raises(MemoryBudgetError) as caught:
            service.create("proj-a", "runlog", content, SYSTEM, now=NOW)
        _assert_refused(caught, budget.MAX_RUNLOG_ENTRIES, count)
        assert "entries" in str(caught.value)


@pytest.mark.parametrize("delta", [-1, 0, 1])
def test_runlog_entry_size_limit(tmp_path: Path, delta: int) -> None:
    service, _ = _service(tmp_path)
    size = budget.MAX_RUNLOG_ENTRY_BYTES + delta
    entry = "- " + "e" * (size - 2)  # the entry is its line without the newline
    content = NoteContent(kind="runlog", title="Runlog", summary=SUMMARY, body=f"# Runlog\n\n{entry}\n")
    if delta <= 0:
        service.create("proj-a", "runlog", content, SYSTEM, now=NOW)
    else:
        with pytest.raises(MemoryBudgetError) as caught:
            service.create("proj-a", "runlog", content, SYSTEM, now=NOW)
        _assert_refused(caught, budget.MAX_RUNLOG_ENTRY_BYTES, size)
        assert "entry 1" in str(caught.value)


@pytest.mark.parametrize("delta", [-1, 0, 1])
def test_body_line_limit(tmp_path: Path, delta: int) -> None:
    service, _ = _service(tmp_path)
    size = budget.MAX_LINE_BYTES + delta
    body = "# Topic\n\n" + "l" * size + "\n"
    if delta <= 0:
        service.create("proj-a", "t", _topic(body), OWNER, now=NOW)
    else:
        with pytest.raises(MemoryBudgetError) as caught:
            service.create("proj-a", "t", _topic(body), OWNER, now=NOW)
        _assert_refused(caught, budget.MAX_LINE_BYTES, size)
        assert "line 3" in str(caught.value)


def test_turkish_and_japanese_bodies_are_counted_in_bytes(tmp_path: Path) -> None:
    service, _ = _service(tmp_path)
    turkish = (
        "\u011f\u00fc\u015f\u0131\u00f6\u00e7 " * 20 + "\n"
    ) * 15  # 15 lines of 261 B: 3,915 B in 2,115 characters
    assert len(turkish) < budget.MAX_NOTE_BODY_BYTES < len(turkish.encode()) + 200
    service.create("proj-a", "tr", _topic(turkish), OWNER, now=NOW)
    japanese = (
        "広告の命名規則と予算の決定" * 10 + "\n"
    ) * 11  # 11 lines of 391 B: 4,301 B in 1,441 characters
    assert len(japanese) < budget.MAX_NOTE_BODY_BYTES < len(japanese.encode())
    with pytest.raises(MemoryBudgetError) as caught:
        service.create("proj-a", "ja", _topic(japanese), OWNER, now=NOW)
    _assert_refused(caught, budget.MAX_NOTE_BODY_BYTES, len(japanese.encode()))
    long_line = "決" * 167 + "\n"  # 167 characters, 501 B
    with pytest.raises(MemoryBudgetError) as line:
        service.create("proj-a", "ja", _topic(long_line), OWNER, now=NOW)
    _assert_refused(line, budget.MAX_LINE_BYTES, 501)


# --- project limits -----------------------------------------------------------------------------------------


@pytest.mark.parametrize("delta", [-1, 0, 1])
def test_active_note_count_limit(tmp_path: Path, delta: int) -> None:
    service, _ = _service(tmp_path)
    count = budget.MAX_ACTIVE_NOTES + delta
    for i in range(count - 1):
        slug = f"note-{i:02d}"
        service.create("proj-a", slug, _distinct(slug), IMPORT, now=NOW + timedelta(minutes=i))
    if delta <= 0:
        service.create("proj-a", "last", _topic(), IMPORT, now=NOW + timedelta(hours=1))
        return
    with pytest.raises(MemoryBudgetError) as caught:
        service.create("proj-a", "last", _topic(), IMPORT, now=NOW + timedelta(hours=1))
    _assert_refused(caught, budget.MAX_ACTIVE_NOTES, count)
    message = str(caught.value)
    assert "archive or merge: note-00, note-01, note-02" in message  # not changed for the longest time
    assert len(service.store.list("proj-a")) == budget.MAX_ACTIVE_NOTES  # nothing written
    # archived notes do not count; restoring one into a full project is refused the same way
    service.archive("proj-a", "note-00", base_revision=1, meta=OWNER, now=NOW + timedelta(hours=2))
    service.create("proj-a", "last", _topic(), IMPORT, now=NOW + timedelta(hours=3))
    with pytest.raises(MemoryBudgetError):
        service.restore("proj-a", "note-00", base_revision=2, meta=OWNER, now=NOW + timedelta(hours=4))
    # the limit is per project (U-09): another project is empty
    service.create("proj-b", "note-00", _topic(), IMPORT, now=NOW)


@pytest.mark.parametrize("delta", [-1, 0, 1])
def test_active_body_bytes_limit(tmp_path: Path, delta: int) -> None:
    service, _ = _service(tmp_path)
    total = budget.MAX_ACTIVE_BODY_BYTES + delta
    for i in range(20):  # 20 x 3,999 B = 79,980 B
        slug = f"note-{i:02d}"
        service.create("proj-a", slug, _distinct(slug, _fill(3_999)), IMPORT, now=NOW + timedelta(minutes=i))
    rest = total - 79_980
    if delta <= 0:
        service.create("proj-a", "last", _topic(_fill(rest)), IMPORT, now=NOW + timedelta(hours=1))
        assert sum(len(n.body.encode()) for n in service.store.list("proj-a")) == total
        return
    with pytest.raises(MemoryBudgetError) as caught:
        service.create("proj-a", "last", _topic(_fill(rest)), IMPORT, now=NOW + timedelta(hours=1))
    _assert_refused(caught, budget.MAX_ACTIVE_BODY_BYTES, total)
    assert "archive or merge: note-00" in str(caught.value)
    # an update is measured with the note's new body in place of its old one
    service.create("proj-a", "last", _topic(_fill(rest - 1)), IMPORT, now=NOW + timedelta(hours=1))
    with pytest.raises(MemoryBudgetError):
        service.update(
            "proj-a", "last", _topic(_fill(rest)), base_revision=1, meta=OWNER, now=NOW + timedelta(hours=2)
        )
    service.update(
        "proj-a", "note-00", _topic(_fill(3_998)), base_revision=1, meta=OWNER, now=NOW + timedelta(hours=2)
    )
    service.update(
        "proj-a", "last", _topic(_fill(rest)), base_revision=1, meta=OWNER, now=NOW + timedelta(hours=2)
    )
    # a revert to a larger snapshot is measured too
    with pytest.raises(MemoryBudgetError):
        service.revert(
            "proj-a", "note-00", to_revision=1, base_revision=2, meta=OWNER, now=NOW + timedelta(hours=3)
        )


@pytest.mark.parametrize("delta", [-1, 0, 1])
def test_archived_bytes_limit(tmp_path: Path, delta: int) -> None:
    service, _engine = _service(tmp_path)
    # Seed archived notes straight through the store (the fixture's history): 250 x 3,999 B = 999,750 B
    for i in range(250):
        service.store.create("proj-a", f"old-{i:03d}", _topic(_fill(3_999)), IMPORT, now=NOW)
        service.store.archive("proj-a", f"old-{i:03d}", base_revision=1, meta=IMPORT, now=NOW)
    total = budget.MAX_ARCHIVED_BYTES + delta
    service.create("proj-a", "last", _topic(_fill(total - 999_750)), IMPORT, now=NOW)
    if delta <= 0:
        service.archive("proj-a", "last", base_revision=1, meta=OWNER, now=NOW)
        return
    with pytest.raises(MemoryBudgetError) as caught:
        service.archive("proj-a", "last", base_revision=1, meta=OWNER, now=NOW)
    _assert_refused(caught, budget.MAX_ARCHIVED_BYTES, total)
    assert "delete an archived note" in str(caught.value)
    assert service.store.get("proj-a", "last").status == "active"


def test_a_full_project_renders_a_brief_within_its_bound(tmp_path: Path) -> None:
    """Every limit full: 30 active notes, 80,000 active body bytes, a full overview and a full runlog."""
    service, _ = _service(tmp_path)
    assert budget.MAX_INDEX_BYTES == 5_600
    assert budget.MAX_BRIEF_BYTES == 8_500
    overview = NoteContent(kind="overview", title="Overview", summary="s" * 100, body=_fill(2_000))
    service.create("proj-a", "overview", overview, OWNER, now=NOW)
    entries = [f"2026-12-{i + 1:02d} Claude Desktop: " + "r" * (297 - 30) for i in range(20)]
    service.create("proj-a", "runlog", _runlog(entries), SYSTEM, now=NOW)
    used = 2_000 + len(_runlog(entries).body.encode())
    per_note = (budget.MAX_ACTIVE_BODY_BYTES - used) // 28
    for i in range(28):
        slug = f"topic-{i:02d}-" + "z" * (budget.MAX_SLUG_BYTES - 9)
        size = per_note if i else budget.MAX_ACTIVE_BODY_BYTES - used - 27 * per_note
        service.create("proj-a", slug, _distinct(slug, _fill(size), summary_bytes=100), IMPORT, now=NOW)
    notes = service.store.list("proj-a")
    assert len(notes) == budget.MAX_ACTIVE_NOTES
    assert sum(len(n.body.encode()) for n in notes) == budget.MAX_ACTIVE_BODY_BYTES

    # The P18.10 line format; its fixed part with the longest slug and summary leaves room for flags.
    lines = [f"- [[{n.slug}]] — {n.summary} (updated {n.updated_at[:10]})" for n in notes]
    assert max(len(line.encode()) for line in lines) <= budget.MAX_INDEX_LINE_BYTES
    header = "h" * budget.BRIEF_HEADER_BYTES
    runlog = next(n for n in notes if n.slug == "runlog")
    last_three = budget.runlog_entries(runlog.body)[-budget.BRIEF_RUNLOG_ENTRIES :]
    overview_body = next(n for n in notes if n.slug == "overview").body
    brief = "\n".join([header, overview_body, *lines, *last_three])
    assert len(brief.encode()) <= budget.MAX_BRIEF_BYTES
    # and nothing more fits: one more note or byte is refused
    with pytest.raises(MemoryBudgetError):
        service.create("proj-a", "one-more", _topic(), OWNER, now=NOW)


# --- agent write rate ---------------------------------------------------------------------------------------


def test_the_61st_agent_write_within_an_hour_is_refused(tmp_path: Path) -> None:
    service, _ = _service(tmp_path)
    start = NOW
    service.create("proj-a", "t", _topic("v0"), AGENT, now=start)
    for i in range(1, budget.MAX_AGENT_WRITES_PER_HOUR):
        service.update(
            "proj-a", "t", _topic(f"v{i}"), base_revision=i, meta=AGENT, now=start + timedelta(seconds=i)
        )
    with pytest.raises(MemoryBudgetError) as caught:
        service.update(
            "proj-a", "t", _topic("v60"), base_revision=60, meta=AGENT, now=start + timedelta(minutes=59)
        )
    _assert_refused(caught, budget.MAX_AGENT_WRITES_PER_HOUR, budget.MAX_AGENT_WRITES_PER_HOUR + 1)
    assert service.store.get("proj-a", "t").current_revision == 60
    # another token, another project, a person and the system are not counted against token-a here
    other = replace(AGENT, actor="token-b")
    service.update(
        "proj-a", "t", _topic("b"), base_revision=60, meta=other, now=start + timedelta(minutes=59)
    )
    service.update(
        "proj-a", "t", _topic("o"), base_revision=61, meta=OWNER, now=start + timedelta(minutes=59)
    )
    service.create("proj-b", "t", _topic(), AGENT, now=start + timedelta(minutes=59))
    # once the first write is more than an hour old, token-a may write again
    service.update(
        "proj-a", "t", _topic("v60"), base_revision=62, meta=AGENT, now=start + timedelta(hours=1, seconds=1)
    )


# --- read answers and revisions -----------------------------------------------------------------------------


@pytest.mark.parametrize("delta", [-1, 0, 1])
def test_read_answers_page_at_the_limit(delta: int) -> None:
    size = budget.MAX_ANSWER_BYTES + delta
    items = ["a" * 6_000, "b" * (size - 6_000)]
    pages = budget.paginate(items)
    assert pages == ([items] if delta <= 0 else [[items[0]], [items[1]]])
    assert all(sum(len(i.encode()) for i in page) <= budget.MAX_ANSWER_BYTES for page in pages)
    with pytest.raises(MemoryBudgetError):
        budget.paginate(["c" * (budget.MAX_ANSWER_BYTES + 1)])


def test_revision_retention() -> None:
    newest = budget.REVISION_KEEP_NEWEST
    days = budget.REVISION_KEEP_DAYS
    # revisions 1..60; 1..9 older than 365 days, 10 exactly 365 days old, 11..60 recent
    revisions = [(r, NOW - timedelta(days=400)) for r in range(1, 10)]
    revisions += [(10, NOW - timedelta(days=days))]
    revisions += [(r, NOW - timedelta(days=1)) for r in range(11, 61)]
    assert budget.revisions_to_drop(revisions, now=NOW) == list(range(1, 10))
    # with only the newest 50, even old revisions are kept
    old = [(r, NOW - timedelta(days=1_000)) for r in range(1, newest + 1)]
    assert budget.revisions_to_drop(old, now=NOW) == []
    assert budget.revisions_to_drop([*old, (newest + 1, NOW - timedelta(days=1_000))], now=NOW) == [1]


# --- the docs table is generated ----------------------------------------------------------------------------


def test_the_docs_limits_table_is_generated_from_the_constants() -> None:
    doc = (REPO / "docs/product/project-memory.md").read_text(encoding="utf-8")
    begin, end = "<!-- memory-budget:begin -->\n", "<!-- memory-budget:end -->"
    assert begin in doc
    assert end in doc
    assert doc.split(begin, 1)[1].split(end, 1)[0] == budget.limits_table()
    assert f"{budget.MAX_BRIEF_BYTES:,}" in budget.limits_table()
