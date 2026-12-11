# SPDX-License-Identifier: AGPL-3.0-only

"""Staleness flags and near-duplicate refusal (P18.09, ADR-0054).

- ``review_by`` defaults to ``verified_at`` + 90 days (hubs except ``decisions``, ``glossary``,
  ``conventions``; topics) or + 180 days (those three); a person's write, or an edit with ``verified=True``,
  moves ``verified_at`` to today; past ``review_by`` the note is stale.
- On create, the word sets of title + summary are compared with every active note of the project by exact
  Jaccard; 0.6 or more is refused with ``memory_duplicate`` naming the note to update, unless the writer
  passes ``distinct_from`` with that slug and a reason.
- ``supersedes`` marks the old note ``superseded by`` the new one; nothing is deleted.
"""

import sqlite3
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest

from mia.memory import budget, freshness
from mia.memory.freshness import MemoryDuplicateError
from mia.memory.kinds import MemoryLinkError
from mia.memory.service import MemoryService
from mia.memory.store import NoteContent, WriteMeta
from mia.state import open_state

NOW = datetime(2026, 12, 12, 9, 0, tzinfo=UTC)
TODAY = NOW.date()
OWNER = WriteMeta(author_kind="owner", actor="panel-session-1", sources=("panel",))
AGENT = WriteMeta(
    author_kind="agent",
    actor="token-a",
    client_name="Claude Desktop",
    reason="learned",
    sources=("conversation",),
)


def _service(tmp_path: Path) -> MemoryService:
    path = tmp_path / "state.sqlite"
    engine = open_state(path)
    with sqlite3.connect(path) as conn:
        for project in ("proj-a", "proj-b"):
            conn.execute(
                "INSERT INTO projects (project_id, name, aliases, created_at) VALUES (?, ?, '[]', ?)",
                (project, project, NOW.isoformat()),
            )
    return MemoryService(engine)


def _note(kind: str, title: str, summary: str, body: str = "Facts.") -> NoteContent:
    return NoteContent(kind=kind, title=title, summary=summary, body=body)


# --- staleness ----------------------------------------------------------------------------------------------


def test_thresholds_are_constants_beside_the_budget_table() -> None:
    assert budget.REVIEW_DAYS == 90
    assert budget.REVIEW_DAYS_LONG == 180
    assert budget.LONG_REVIEW_KINDS == ("decisions", "glossary", "conventions")
    assert budget.DUPLICATE_JACCARD == 0.6
    table = budget.limits_table()
    assert "90 days" in table
    assert "180 days" in table
    assert "0.6" in table


def test_a_topic_verified_91_days_ago_is_stale_and_a_decision_is_not(tmp_path: Path) -> None:
    service = _service(tmp_path)
    then = NOW - timedelta(days=91)
    topic = service.create(
        "proj-a", "aso-keywords", _note("topic", "ASO keywords", "Which keywords we target"), OWNER, now=then
    )
    decisions = service.create(
        "proj-a",
        "decisions",
        _note("decisions", "Decisions", "Dated owner decisions with reasons"),
        OWNER,
        now=then,
    )
    assert topic.verified_at == then.date().isoformat()
    assert topic.review_by == (then.date() + timedelta(days=90)).isoformat()
    assert decisions.review_by == (then.date() + timedelta(days=180)).isoformat()
    assert freshness.is_stale(topic, today=TODAY) is True
    assert freshness.is_stale(decisions, today=TODAY) is False


def test_stale_only_past_review_by(tmp_path: Path) -> None:
    service = _service(tmp_path)
    glossary = service.create(
        "proj-a",
        "glossary",
        _note("glossary", "Glossary", "Project terms and campaign codes"),
        OWNER,
        now=NOW - timedelta(days=180),
    )
    ads = service.create(
        "proj-a",
        "ads",
        _note("ads", "Ads", "Ad networks and how campaigns run"),
        OWNER,
        now=NOW - timedelta(days=90),
    )
    assert freshness.is_stale(ads, today=TODAY) is False  # review_by is today
    assert freshness.is_stale(ads, today=TODAY + timedelta(days=1)) is True
    assert freshness.is_stale(glossary, today=TODAY) is False
    assert freshness.is_stale(glossary, today=TODAY + timedelta(days=1)) is True


def test_the_runlog_is_never_stale(tmp_path: Path) -> None:
    service = _service(tmp_path)
    runlog = service.log("proj-a", "First entry", [], OWNER, now=NOW - timedelta(days=400))
    assert freshness.is_stale(runlog, today=TODAY) is False


def test_an_agent_edit_keeps_verified_at_unless_verified(tmp_path: Path) -> None:
    service = _service(tmp_path)
    then = NOW - timedelta(days=91)
    note = service.create(
        "proj-a", "aso-keywords", _note("topic", "ASO keywords", "Which keywords we target"), OWNER, now=then
    )
    edited = service.update(
        "proj-a",
        "aso-keywords",
        _note("topic", "ASO keywords", "Which keywords we target", "More facts."),
        base_revision=note.current_revision,
        meta=AGENT,
        now=NOW,
    )
    assert edited.verified_at == then.date().isoformat()
    assert freshness.is_stale(edited, today=TODAY) is True

    verified = service.update(
        "proj-a",
        "aso-keywords",
        _note("topic", "ASO keywords", "Which keywords we target", "Checked facts."),
        base_revision=edited.current_revision,
        meta=AGENT,
        now=NOW,
        verified=True,
    )
    assert verified.verified_at == TODAY.isoformat()
    assert verified.review_by == (TODAY + timedelta(days=90)).isoformat()
    assert freshness.is_stale(verified, today=TODAY) is False


def test_an_owner_write_moves_verified_at_to_today(tmp_path: Path) -> None:
    service = _service(tmp_path)
    then = NOW - timedelta(days=91)
    note = service.create(
        "proj-a", "aso-keywords", _note("topic", "ASO keywords", "Which keywords we target"), AGENT, now=then
    )
    assert note.verified_at == then.date().isoformat()  # a new note is verified the day it is written
    owner = service.update(
        "proj-a",
        "aso-keywords",
        _note("topic", "ASO keywords", "Which keywords we target", "Owner facts."),
        base_revision=note.current_revision,
        meta=OWNER,
        now=NOW,
    )
    assert owner.verified_at == TODAY.isoformat()
    assert freshness.is_stale(owner, today=TODAY) is False


def test_an_agent_cannot_set_its_own_verification_dates(tmp_path: Path) -> None:
    service = _service(tmp_path)
    content = NoteContent(
        kind="topic",
        title="ASO keywords",
        summary="Which keywords we target",
        body="Facts.",
        verified_at="2030-01-01",
        review_by="2031-01-01",
    )
    note = service.create("proj-a", "aso-keywords", content, AGENT, now=NOW)
    assert note.verified_at == TODAY.isoformat()
    assert note.review_by == (TODAY + timedelta(days=90)).isoformat()


def test_review_by_helper() -> None:
    assert freshness.review_by("topic", date(2026, 1, 1)) == date(2026, 4, 1)
    assert freshness.review_by("conventions", date(2026, 1, 1)) == date(2026, 6, 30)


# --- near-duplicate refusal ---------------------------------------------------------------------------------


def test_words_and_jaccard() -> None:
    assert freshness.words("Meta ads: campaign_naming, Größe ÉTÉ 広告 2026!") == frozenset(
        {"meta", "ads", "campaign", "naming", "größe", "été", "広告", "2026"}
    )
    assert freshness.jaccard(frozenset({"a", "b"}), frozenset({"b", "c"})) == pytest.approx(1 / 3)
    assert freshness.jaccard(frozenset(), frozenset()) == 0.0


def test_a_near_copy_is_refused_and_accepted_with_distinct_from_and_a_reason(tmp_path: Path) -> None:
    service = _service(tmp_path)
    summary = "How Meta campaigns are named"
    service.create(
        "proj-a", "meta-ads-naming", _note("topic", "Meta ads campaign naming", summary), OWNER, now=NOW
    )
    near = _note("topic", "Meta campaign naming for ads", summary)
    with pytest.raises(MemoryDuplicateError) as refused:
        service.create("proj-a", "meta-naming", near, AGENT, now=NOW)
    assert refused.value.code == "memory_duplicate"
    assert str(refused.value) == (
        "memory_duplicate: looks like [[meta-ads-naming]]; update it with memory_edit, or pass"
        ' distinct_from: ["meta-ads-naming"] with a reason'
    )
    assert [n.slug for n in service.store.list("proj-a")] == ["meta-ads-naming"]

    no_reason = WriteMeta(author_kind="owner", actor="panel-session-1", sources=("panel",))
    with pytest.raises(MemoryDuplicateError):
        service.create("proj-a", "meta-naming", near, no_reason, now=NOW, distinct_from=["meta-ads-naming"])
    with pytest.raises(MemoryDuplicateError):
        service.create("proj-a", "meta-naming", near, AGENT, now=NOW, distinct_from=["other-note"])

    created = service.create("proj-a", "meta-naming", near, AGENT, now=NOW, distinct_from=["meta-ads-naming"])
    assert created.slug == "meta-naming"


def test_the_threshold_is_inclusive_and_only_active_notes_of_the_project_count(tmp_path: Path) -> None:
    service = _service(tmp_path)
    first = _note("topic", "Alpha beta", "gamma delta epsilon zeta")
    # 6 shared words out of 10: exactly 0.6, refused
    second = _note("topic", "Alpha beta", "gamma delta epsilon zeta iota kappa lambda mu")
    # 6 shared words out of 11: below 0.6, accepted
    third = _note("topic", "Alpha beta", "gamma delta epsilon zeta iota kappa lambda mu nu")
    service.create("proj-a", "first", first, OWNER, now=NOW)
    with pytest.raises(MemoryDuplicateError):
        service.create("proj-a", "second", second, OWNER, now=NOW)
    service.create("proj-b", "second", second, OWNER, now=NOW)  # another project is never compared (U-09)
    service.create("proj-a", "third", third, OWNER, now=NOW)
    # an archived note is not compared
    note = service.store.get("proj-a", "first")
    service.archive("proj-a", "first", base_revision=note.current_revision, meta=OWNER, now=NOW)
    service.create(
        "proj-a", "second", _note("topic", "Alpha beta", "gamma delta epsilon zeta"), OWNER, now=NOW
    )


def test_below_the_threshold_is_accepted(tmp_path: Path) -> None:
    service = _service(tmp_path)
    service.create(
        "proj-a",
        "meta-ads-naming",
        _note("topic", "Meta ads campaign naming", "How Meta campaigns are named"),
        OWNER,
        now=NOW,
    )
    service.create(
        "proj-a",
        "tiktok-naming",
        _note("topic", "TikTok creative rotation", "When TikTok creatives are swapped"),
        OWNER,
        now=NOW,
    )
    assert len(service.store.list("proj-a")) == 2


# --- supersedes ---------------------------------------------------------------------------------------------


def test_supersedes_marks_the_old_note_and_deletes_nothing(tmp_path: Path) -> None:
    service = _service(tmp_path)
    service.create(
        "proj-a",
        "pricing-2025",
        _note("topic", "Pricing decision 2025", "Weekly plan at 4.99 chosen in 2025"),
        OWNER,
        now=NOW,
    )
    new = NoteContent(
        kind="topic",
        title="Pricing change 2026",
        summary="Monthly plan replaces the weekly one",
        body="Facts.",
        supersedes="pricing-2025",
    )
    service.create("proj-a", "pricing-2026", new, OWNER, now=NOW)
    notes = service.store.list("proj-a")
    assert [n.slug for n in notes] == ["pricing-2025", "pricing-2026"]
    assert freshness.superseded_by(notes) == {"pricing-2025": "pricing-2026"}
    assert freshness.flags(notes[0], notes, today=TODAY) == ("superseded by [[pricing-2026]]",)


def test_supersedes_must_name_another_note_of_the_project(tmp_path: Path) -> None:
    service = _service(tmp_path)
    service.create(
        "proj-b",
        "pricing-2025",
        _note("topic", "Pricing decision 2025", "Weekly plan at 4.99 chosen in 2025"),
        OWNER,
        now=NOW,
    )
    new = NoteContent(
        kind="topic",
        title="Pricing change 2026",
        summary="Monthly plan replaces the weekly one",
        body="Facts.",
        supersedes="pricing-2025",
    )
    with pytest.raises(MemoryLinkError):
        service.create("proj-a", "pricing-2026", new, OWNER, now=NOW)
    with pytest.raises(MemoryLinkError):
        service.create(
            "proj-b",
            "pricing-2026",
            NoteContent(**{**new.__dict__, "supersedes": "pricing-2026"}),
            OWNER,
            now=NOW,
        )


def test_flags_show_stale(tmp_path: Path) -> None:
    service = _service(tmp_path)
    note = service.create(
        "proj-a",
        "aso-keywords",
        _note("topic", "ASO keywords", "Which keywords we target"),
        OWNER,
        now=NOW - timedelta(days=91),
    )
    assert freshness.flags(note, [note], today=TODAY) == ("stale",)
