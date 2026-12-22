# SPDX-License-Identifier: AGPL-3.0-only

"""The demo project memory (P18.11, P22.07): a few notes, so the memory tools have something to read.

``mia demo`` seeds the puzzle game (``ADS_PROJECT_ID``) with the ``overview`` and ``ads`` hubs, one topic note
the ``ads`` hub links to, and three runlog entries. Its ``campaign-naming`` topic describes the names the demo
campaigns really carry (``<app> <platform> <account key>``, ``mia.demo.identity``), so memory and data agree
(P22.07). The recipe app (``STORY_PROJECT_ID``) gets its ``overview`` hub only (P22.07, G-11): what the app is
for, its audience, its plans and its one code base, and no finding, so the first conversation of the demo
story starts from a brief that is not empty and finds the cause itself. The habit tracker stays empty. Every
note is written through ``MemoryService`` (the one write pipeline, ADR-0054) as a system write, so the seed
passes the same kind, budget and screening checks as any other write. A project that already has notes is
left as it is, so a second ``mia demo`` changes nothing. The text is invented and states no figure (U-01).
"""

from datetime import datetime
from typing import Final

from sqlalchemy import Engine

from mia.demo.identity import (
    ADS_PROJECT_ID,
    PROJECT_NAMES,
    STORY_PROJECT_ID,
    build_identity,
    project_slug,
    repository_name,
)
from mia.memory.service import MemoryService
from mia.memory.store import NoteContent, WriteMeta
from mia.state.projects import ProjectStore

__all__ = ["DEMO_MEMORY_PROJECT", "seed_memory", "seed_memory_counts"]

DEMO_MEMORY_PROJECT: Final = ADS_PROJECT_ID
_APP: Final = PROJECT_NAMES[0]
_RECIPE: Final = PROJECT_NAMES[2]
_META: Final = WriteMeta(
    author_kind="system", client_name="MIA demo", reason="demo seed", sources=("mia demo",)
)
_TOPIC: Final = "campaign-naming"


def _example_names() -> str:
    """Two real campaign names of the puzzle game (``<app> <platform> <account key>``), in code spans."""
    names = sorted(c.name for c in build_identity().campaigns if c.name.startswith(f"{_APP} "))
    picks = [n for n in names if n.endswith((" sea", " org"))][:2] or names[:2]
    return " and ".join(f"`{n}`" for n in picks)


_NOTES: Final[tuple[tuple[str, NoteContent], ...]] = (
    (
        _TOPIC,
        NoteContent(
            kind="topic",
            title="Campaign naming",
            summary=f"How {_APP} campaigns are named on every ad network",
            body=(
                "# Campaign naming\n\n## Facts\n\n"
                "- The naming scheme is `<app> <platform> <account>`: the app's name, `ios` or `android`,"
                " and the key of the ad account that runs the campaign, for example"
                f" {_example_names()}.\n"
                "- One campaign per app, platform and ad account; the countries it targets are set in the"
                " campaign, not in its name.\n"
                "- `Website traffic` campaigns promote the website, not an app, and are left out of app"
                " comparisons.\n\n"
                "## Sources\n\n- The owner, when the demo was set up.\n"
            ),
        ),
    ),
    (
        "ads",
        NoteContent(
            kind="ads",
            title="Ads",
            summary=f"Which networks {_APP} advertises on and how campaigns are organised",
            body=(
                "# Ads\n\n## Networks\n\n- Meta and Google Ads for installs; Apple Ads for search on iOS.\n\n"
                "## Campaign structure and naming\n\n- One campaign per app, platform and ad account; see"
                " [[campaign-naming]].\n\n"
                "## What was tried and why\n\n- A broad worldwide campaign was tried first and split by"
                " country after a month.\n"
            ),
        ),
    ),
    (
        "overview",
        NoteContent(
            kind="overview",
            title="Overview",
            summary=f"{_APP}: a casual puzzle game for iOS and Android with a subscription",
            body=(
                "# Overview\n\n## What the app is for\n\n"
                "- Short daily puzzles for adults who play in breaks.\n\n"
                "## Audience\n\n- English-speaking casual players, mostly in the United States.\n\n"
                "## Business model\n\n- A weekly and a yearly subscription through RevenueCat, plus rewarded"
                " ads.\n\n## Positioning\n\n- Calm, no timers; see [[ads]] for how it is advertised.\n"
            ),
        ),
    ),
)
_RECIPE_OVERVIEW: Final = NoteContent(
    kind="overview",
    title="Overview",
    summary=f"{_RECIPE}: recipe import, cooking mode and meal plans; iOS and Android subscription app",
    body=(
        "# Overview\n\n## What the app is for\n\n"
        "- Save recipes from any link, cook them step by step and plan the week's meals.\n\n"
        "## Audience\n\n- Home cooks. Largest markets: Turkey, the United States and Germany, then Brazil;"
        " Japan is small.\n\n"
        "## Business model\n\n- Subscription through RevenueCat: an annual plan with a 7-day free trial and a"
        " monthly plan without a trial.\n\n"
        "## Positioning\n\n- Fastest recipe import. One React Native code base for iOS and Android"
        f" (repository {repository_name(project_slug(_RECIPE))}).\n"
    ),
)
"""The recipe app's overview hub (demo-story §3): no finding and no figure (G-11)."""
_RUNLOG: Final[tuple[tuple[str, tuple[str, ...]], ...]] = (
    ("wrote the overview from the owner's description of the app", ("overview",)),
    ("noted the campaign naming scheme the owner uses", (_TOPIC,)),
    ("recorded the ad networks and the country split", ("ads",)),
)


def seed_memory(engine: Engine, *, now: datetime) -> int:
    """Seed the demo notes of the puzzle game and the recipe app's overview; returns the notes created.

    Each project is seeded only while it has no note at all (archived ones count), so a second run, or a
    project whose notes the owner changed, gets nothing (0 when every seeded project already has notes)."""
    return sum(seed_memory_counts(engine, now=now).values())


def seed_memory_counts(engine: Engine, *, now: datetime) -> dict[str, int]:
    """``seed_memory`` per project (P22.08, for the ``mia demo`` output): project ID -> notes created, the
    runlog counted as one note; a project that already had notes maps to 0, and a project the store does not
    hold (a one- or two-project demo has no recipe app) is skipped and left out."""
    service = MemoryService(engine)
    existing = {p.project_id for p in ProjectStore(engine).snapshot().projects}
    created = {pid: 0 for pid in (DEMO_MEMORY_PROJECT, STORY_PROJECT_ID) if pid in existing}
    if DEMO_MEMORY_PROJECT in existing and not service.store.list(DEMO_MEMORY_PROJECT, include_archived=True):
        for slug, content in _NOTES:
            service.create(DEMO_MEMORY_PROJECT, slug, content, _META, now=now)
        for text, refs in _RUNLOG:
            service.log(DEMO_MEMORY_PROJECT, text, refs, _META, now=now)
        created[DEMO_MEMORY_PROJECT] = len(_NOTES) + 1
    if STORY_PROJECT_ID in existing and not service.store.list(STORY_PROJECT_ID, include_archived=True):
        service.create(STORY_PROJECT_ID, "overview", _RECIPE_OVERVIEW, _META, now=now)
        created[STORY_PROJECT_ID] = 1
    return created
