# SPDX-License-Identifier: AGPL-3.0-only

"""P18.04: every note has a known kind, a valid slug and resolvable links; hubs exist once per project.

- a second ``ads`` hub, the slug ``Ads Notes``, a topic named ``revenue``, a broken ``[[revenu]]`` (hint
  ``revenue``) and an HTML block are refused;
- ``[[ads#meta]]`` resolves to the ``ads`` note; a link to an archived note is refused;
- Markdown links go only to ``http(s)``;
- backlinks of ``ads`` list the active notes that link to it;
- every kind has an English template (headings only) and is documented in ``docs/product/project-memory.md``.
"""

import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from mia.memory.kinds import (
    HUB_KINDS,
    KINDS,
    TEMPLATES,
    MemoryKindError,
    MemoryLinkError,
    MemoryMarkdownError,
    backlinks,
    check_note,
    parse_links,
)
from mia.memory.store import MemoryStore, Note, NoteContent, WriteMeta
from mia.state import open_state

NOW = datetime(2026, 12, 12, 9, 0, tzinfo=UTC)
OWNER = WriteMeta(author_kind="owner", actor="panel-session-1", sources=("panel",))
REPO = Path(__file__).resolve().parents[3]


def _content(kind: str, body: str = "Plain text.", *, title: str = "Title") -> NoteContent:
    return NoteContent(kind=kind, title=title, summary="A one-line summary of this note", body=body)


@pytest.fixture
def store(tmp_path: Path) -> MemoryStore:
    path = tmp_path / "state.sqlite"
    engine = open_state(path)
    with sqlite3.connect(path) as conn:
        for project in ("proj-a", "proj-b"):
            conn.execute(
                "INSERT INTO projects (project_id, name, aliases, created_at) VALUES (?, ?, '[]', ?)",
                (project, project, NOW.isoformat()),
            )
    return MemoryStore(engine)


def _write(store: MemoryStore, project: str, slug: str, content: NoteContent) -> Note:
    notes = store.list(project, include_archived=True)
    checked = check_note(notes, slug, content, creating=True)
    return store.create(project, slug, checked, OWNER, now=NOW)


def test_kinds_hubs_and_templates() -> None:
    assert HUB_KINDS == (
        "overview",
        "product",
        "ads",
        "revenue",
        "data-notes",
        "decisions",
        "glossary",
        "conventions",
    )
    assert (*HUB_KINDS, "topic", "runlog") == KINDS
    for kind in KINDS:
        lines = [line for line in TEMPLATES[kind].splitlines() if line.strip()]
        assert lines, kind
        assert all(line.startswith("#") for line in lines), f"{kind} template is headings only"
        assert all(line.isascii() for line in lines)


def test_second_hub_is_refused(store: MemoryStore) -> None:
    _write(store, "proj-a", "ads", _content("ads"))
    with pytest.raises(MemoryKindError, match="already has the 'ads' hub"):
        check_note(store.list("proj-a", include_archived=True), "ads", _content("ads"), creating=True)
    # an archived hub still counts: restore it instead of creating a second one
    note = store.get("proj-a", "ads")
    store.archive("proj-a", "ads", base_revision=note.current_revision, meta=OWNER, now=NOW)
    with pytest.raises(MemoryKindError, match="already has the 'ads' hub"):
        check_note(store.list("proj-a", include_archived=True), "ads", _content("ads"), creating=True)
    # the other project has no ads hub yet
    _write(store, "proj-b", "ads", _content("ads"))


def test_hub_slug_equals_kind() -> None:
    with pytest.raises(MemoryKindError, match="slug of the 'ads' hub is 'ads'"):
        check_note([], "ads-notes", _content("ads"), creating=True)


@pytest.mark.parametrize(
    "slug",
    ["Ads Notes", "ads_notes", "-ads", "ads-", "ads--notes", "", "reklâm", "a" * 41, "ADS"],
)
def test_invalid_topic_slug_is_refused(slug: str) -> None:
    with pytest.raises(MemoryKindError, match="slug"):
        check_note([], slug, _content("topic"), creating=True)


def test_topic_slug_at_limit_is_accepted() -> None:
    assert check_note([], "a" * 40, _content("topic"), creating=True).kind == "topic"
    assert check_note([], "aso-keywords-2", _content("topic"), creating=True).kind == "topic"


@pytest.mark.parametrize("slug", ["revenue", "topic", "runlog", "index", "rules", "runlog-2026-11"])
def test_topic_named_like_a_kind_or_page_is_refused(slug: str) -> None:
    with pytest.raises(MemoryKindError, match="reserved"):
        check_note([], slug, _content("topic"), creating=True)


def test_unknown_kind_is_refused() -> None:
    with pytest.raises(MemoryKindError, match="unknown kind 'notes'"):
        check_note([], "notes", _content("notes"), creating=True)


def test_runlog_slugs() -> None:
    assert check_note([], "runlog", _content("runlog"), creating=True).kind == "runlog"
    assert check_note([], "runlog-2026-11", _content("runlog"), creating=True).kind == "runlog"
    with pytest.raises(MemoryKindError, match="runlog"):
        check_note([], "runlog-notes", _content("runlog"), creating=True)


def test_kind_cannot_change_on_edit(store: MemoryStore) -> None:
    note = _write(store, "proj-a", "competitors", _content("topic"))
    with pytest.raises(MemoryKindError, match="kind"):
        check_note([note], "competitors", _content("glossary"), creating=False)


def test_broken_link_is_refused_with_nearest_slug_hint(store: MemoryStore) -> None:
    _write(store, "proj-a", "revenue", _content("revenue"))
    _write(store, "proj-b", "revenu-b", _content("topic"))
    with pytest.raises(MemoryLinkError) as refused:
        check_note(
            store.list("proj-a", include_archived=True),
            "ads",
            _content("ads", "Revenue truth: see [[revenu]]."),
            creating=True,
        )
    message = str(refused.value)
    assert "[[revenu]]" in message
    assert "did you mean [[revenue]]" in message
    assert "revenu-b" not in message  # hints come from the same project only (U-09)


def test_link_to_archived_note_is_refused(store: MemoryStore) -> None:
    note = _write(store, "proj-a", "competitors", _content("topic"))
    store.archive("proj-a", "competitors", base_revision=note.current_revision, meta=OWNER, now=NOW)
    with pytest.raises(MemoryLinkError, match="archived"):
        check_note(
            store.list("proj-a", include_archived=True),
            "ads",
            _content("ads", "See [[competitors]]."),
            creating=True,
        )


def test_heading_link_resolves_and_links_are_parsed(store: MemoryStore) -> None:
    _write(store, "proj-a", "ads", _content("ads", "# Ads\n\n## Meta\n\nAdvantage+ only."))
    checked = check_note(
        store.list("proj-a", include_archived=True),
        "aso-keywords",
        _content("topic", "Meta details in [[ads#meta]]; again [[ads]] and [[aso-keywords]]."),
        creating=True,
    )
    assert checked.links == ("ads", "aso-keywords")
    assert parse_links("[[ads#meta]] [[revenue]] [[ads]]") == (
        ("ads", "meta"),
        ("revenue", None),
        ("ads", None),
    )


def test_links_inside_code_are_not_links() -> None:
    body = "Use `[[not-a-link]]` literally.\n\n```\n[[also-not]]\n<div>\n```\n"
    assert check_note([], "syntax", _content("topic", body), creating=True).links == ()


@pytest.mark.parametrize(
    "body",
    [
        "<div>hidden</div>",
        "Text\n\n<details><summary>x</summary>secret</details>\n",
        "inline <span style='display:none'>x</span> text",
        "<!-- a comment the reader never sees -->",
        "<img src=x onerror=alert(1)>",
    ],
)
def test_raw_html_is_refused(body: str) -> None:
    with pytest.raises(MemoryMarkdownError, match="HTML"):
        check_note([], "notes-html", _content("topic", body), creating=True)


def test_comparison_text_is_not_html() -> None:
    body = "CPI < 2 and ROAS > 1 is a rule of thumb the owner wrote; 3 <4 too."
    assert check_note([], "rules-of-thumb", _content("topic", body), creating=True).body == body


@pytest.mark.parametrize(
    "body",
    [
        "[x](javascript:alert(1))",
        "[x](file:///etc/passwd)",
        "[x](mailto:a@example.com)",
        "[x](./other.md)",
        "![pixel](data:image/png;base64,AAAA)",
        "[ref]: ftp://example.com/x",
        "<mailto:a@example.com>",
    ],
)
def test_non_http_markdown_link_is_refused(body: str) -> None:
    with pytest.raises(MemoryMarkdownError, match="http"):
        check_note([], "links", _content("topic", body), creating=True)


def test_http_links_are_accepted() -> None:
    body = "[docs](https://developer.apple.com/x) and [old](http://example.com) and <https://example.com>"
    assert check_note([], "links", _content("topic", body), creating=True).body == body


def test_backlinks_of_ads(store: MemoryStore) -> None:
    _write(store, "proj-a", "ads", _content("ads"))
    _write(store, "proj-a", "revenue", _content("revenue", "Spend is in [[ads#meta]]."))
    _write(store, "proj-a", "competitors", _content("topic", "They outbid us, see [[ads]]."))
    archived = _write(store, "proj-a", "old-plan", _content("topic", "Was in [[ads]]."))
    store.archive(
        "proj-a", "old-plan", base_revision=archived.current_revision, meta=OWNER, now=NOW + timedelta(1)
    )
    _write(store, "proj-a", "glossary", _content("glossary", "No links."))
    _write(store, "proj-b", "ads", _content("ads"))
    _write(store, "proj-b", "competitors", _content("topic", "[[ads]]"))

    assert backlinks(store.list("proj-a", include_archived=True), "ads") == ("competitors", "revenue")
    assert backlinks(store.list("proj-a"), "glossary") == ()


def test_kinds_and_templates_are_documented() -> None:
    doc = (REPO / "docs/product/project-memory.md").read_text(encoding="utf-8")
    for kind in KINDS:
        assert f"`{kind}`" in doc, kind
        for heading in TEMPLATES[kind].splitlines():
            if heading.strip():
                assert heading.lstrip("# ").strip() in doc, (kind, heading)
    readme = (REPO / "docs/README.md").read_text(encoding="utf-8")
    assert "product/project-memory.md" in readme
