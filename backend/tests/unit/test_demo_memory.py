# SPDX-License-Identifier: AGPL-3.0-only

"""P22.07 (G-11): the demo memory seed of the recipe app and the puzzle game's campaign-naming note.

``mia demo`` seeds the recipe app (``STORY_PROJECT_ID``) with an ``overview`` hub, so its first
``project_overview`` brief is not empty but holds no finding; the puzzle game's ``campaign-naming`` topic
describes the names the demo campaigns really carry (``<app> <platform> <account key>``), so memory and data
agree; a second ``mia demo`` writes no memory revision; and no seeded note, nor any note text of the story
eval's fixtures (``tests/eval/fixtures/story-notes/``), holds a figure (owner decision M41: a number next to a
metric word or a currency amount) that would need a date and a source.
"""

from collections.abc import Iterator
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from mcp.server.auth.middleware.auth_context import auth_context_var
from mcp.server.auth.middleware.bearer_auth import AuthenticatedUser
from sqlalchemy import Engine, func, select

from mia.app import create_app
from mia.demo.generator import write_demo
from mia.demo.identity import (
    ADS_PROJECT_ID,
    PROJECT_NAMES,
    REFUND_PROJECT_ID,
    STORY_PROJECT_ID,
    build_identity,
    product_prefix,
)
from mia.demo.memory import seed_memory
from mia.demo.repo import DEMO_REPO
from mia.demo.story import store_identifier
from mia.mcp.reader import Caller
from mia.memory.budget import MAX_OVERVIEW_BODY_BYTES, size
from mia.memory.figures import find_figures
from mia.memory.store import MemoryStore
from mia.state import open_state, state_path
from mia.state.projects import ProjectStore
from mia.state.schema import memory_revisions
from tests._admin_setup import setup_code
from tests.eval.stories import NOTE_FIELDS, render_note

PASSWORD = "correct horse battery staple"  # noqa: S105 - a test password
NOW = datetime(2026, 12, 22, 9, 0, tzinfo=UTC)
STORY_NOTES = Path(__file__).resolve().parents[1] / "eval" / "fixtures" / "story-notes"


@pytest.fixture
def site(data_dir: Path, tmp_path: Path) -> Iterator[TestClient]:
    with TestClient(create_app(master_key_path=tmp_path / "secrets" / "mia_master_key")) as client:
        code = setup_code(client)
        assert client.post("/api/auth/setup", json={"password": PASSWORD, "code": code}).status_code == 201
        engine: Engine = client.app.state.state_engine  # type: ignore[attr-defined]
        write_demo(data_dir, ProjectStore(engine), end=date(2025, 10, 31), months=1)
        yield client


def _engine(client: TestClient) -> Engine:
    return client.app.state.state_engine  # type: ignore[attr-defined,no-any-return]


def _revisions(engine: Engine) -> int:
    with engine.connect() as conn:
        return int(conn.execute(select(func.count()).select_from(memory_revisions)).scalar_one())


async def _overview(client: TestClient, project: str) -> dict[str, Any]:
    caller = Caller("tok-recipe", ("read",), (project,))
    marker = auth_context_var.set(AuthenticatedUser(caller.access_token()))
    try:
        result = await client.app.state.mcp_server.call_tool(  # type: ignore[attr-defined]
            "project_overview", {"project": project}
        )
    finally:
        auth_context_var.reset(marker)
    assert not result.is_error, result.content
    return dict(result.structured_content)


async def test_the_recipe_apps_brief_holds_the_seeded_overview(site: TestClient) -> None:
    store = MemoryStore(_engine(site))
    [overview] = store.list(STORY_PROJECT_ID)
    assert (overview.slug, overview.kind) == ("overview", "overview")
    assert overview.confirmed_revision is None or overview.confirmed_revision >= 1
    # what the app is for, its audience, the two plans and the one code base with its repository
    body = overview.body
    for fact in ("Turkey", "United States", "Germany", "Brazil", "Japan", "annual", "monthly", "7-day"):
        assert fact in body, fact
    assert f"repository {DEMO_REPO}" in body
    assert "React Native" in body
    assert size(body) <= MAX_OVERVIEW_BODY_BYTES
    assert 300 <= size(body) <= 700  # about 490 B (task spec P22.07)
    data = await _overview(site, STORY_PROJECT_ID)
    brief = data["memory"]["brief"]
    assert "React Native" in brief
    assert DEMO_REPO in brief
    assert data["memory"]["notes"] == 1
    # the habit tracker stays empty: the memory beat of scn_project_memory starts there
    assert MemoryStore(_engine(site)).list(REFUND_PROJECT_ID) == []


def test_a_second_mia_demo_writes_no_memory_revision(site: TestClient, data_dir: Path) -> None:
    engine = _engine(site)
    before = _revisions(engine)
    assert before > 0
    write_demo(data_dir, ProjectStore(engine), end=date(2025, 10, 31), months=1)
    assert seed_memory(engine, now=NOW) == 0
    assert _revisions(engine) == before


def test_a_project_with_notes_is_left_as_it_is(site: TestClient) -> None:
    engine = _engine(site)
    store = MemoryStore(engine)
    # every demo project that has notes keeps them: a reseed adds nothing and changes nothing
    puzzle = [n.slug for n in store.list(ADS_PROJECT_ID)]
    before = _revisions(engine)
    assert seed_memory(engine, now=NOW) == 0
    assert [n.slug for n in store.list(ADS_PROJECT_ID)] == puzzle
    assert _revisions(engine) == before


def test_the_campaign_naming_note_names_real_demo_campaigns_of_its_project(site: TestClient) -> None:
    [note] = [n for n in MemoryStore(_engine(site)).list(ADS_PROJECT_ID) if n.slug == "campaign-naming"]
    identity = build_identity()
    own = [c.name for c in identity.campaigns if c.name.startswith(f"{PROJECT_NAMES[0]} ")]
    assert own
    named = [name for name in own if f"`{name}`" in note.body]
    assert named, note.body
    assert "meta-us-installs" not in note.body  # the old convention the data never had
    others = [c.name for c in identity.campaigns if c.name.startswith(PROJECT_NAMES[1])]
    assert not [name for name in others if name in note.body]


def _note_texts(site: TestClient) -> list[tuple[str, str]]:
    store = MemoryStore(_engine(site))
    seeded = [
        (f"{p}/{n.slug}", "\n".join((n.summary, n.body)))
        for p in (ADS_PROJECT_ID, STORY_PROJECT_ID)
        for n in store.list(p)
    ]
    fixtures = sorted(STORY_NOTES.glob("*.md")) + sorted(STORY_NOTES.glob("*.txt"))
    assert {f.stem for f in fixtures} >= {"topic", "product", "decisions", "runlog"}
    values = _note_values()
    return seeded + [(f.name, render_note(f.name, values)) for f in fixtures]


def _note_values() -> dict[str, str]:
    """The memory beat's fields from the name constants (the story eval reads them from tools and truths)."""
    [recipe] = [p for p in build_identity().projects if p.project_id == STORY_PROJECT_ID]
    annual = {
        s: store_identifier(product_prefix(STORY_PROJECT_ID), "annual", s)
        for s in ("app_store", "play_store")
    }
    values = {
        "app": recipe.name,
        "repo": DEMO_REPO,
        "annual_ios": annual["app_store"],
        "annual_android": annual["play_store"],
    }
    assert tuple(values) == NOTE_FIELDS
    return values


def test_the_story_notes_spell_no_demo_name_and_render_from_the_constants() -> None:
    # P22 root cause: the fixtures hold placeholders, so a rename is ``mia.demo.identity`` alone
    values = _note_values()
    rendered = {f.name: render_note(f.name, values) for f in sorted(STORY_NOTES.iterdir())}
    for name, text in rendered.items():
        raw = (STORY_NOTES / name).read_text(encoding="utf-8")
        assert not [v for v in values.values() if v in raw], name
        assert "$" not in text, name
    assert f'Meta "{values["app"]} android main"' in rendered["decisions.md"]
    assert f"`{values['annual_android']}` in core.products" in rendered["topic.md"]
    assert f"repo:{DEMO_REPO}:app.json" in rendered["notes.json"]


def test_no_seeded_or_fixture_note_holds_an_undated_figure(site: TestClient) -> None:
    texts = _note_texts(site)
    assert len(texts) >= 8
    figures = {name: find_figures(text) for name, text in texts if find_figures(text)}
    assert figures == {}


@pytest.mark.parametrize("projects", [1, 2])
def test_a_demo_with_fewer_projects_seeds_only_the_projects_it_has(tmp_path: Path, projects: int) -> None:
    # P22 review r1: a one- or two-project demo has no recipe app; the seed skips it and the load completes
    folder = tmp_path / f"demo-{projects}"
    engine = open_state(state_path(folder))
    try:
        demo = write_demo(
            folder, ProjectStore(engine), end=date(2025, 10, 31), months=1, projects_count=projects
        )
        store = MemoryStore(engine)
        assert store.list(ADS_PROJECT_ID)
        assert not store.list(STORY_PROJECT_ID, include_archived=True)
    finally:
        engine.dispose()
    assert demo.written
    assert dict(demo.memory) == {PROJECT_NAMES[0]: 4}
