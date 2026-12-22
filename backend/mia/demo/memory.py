# SPDX-License-Identifier: AGPL-3.0-only

"""The demo project memory (P18.11): a few notes of the puzzle game (``ADS_PROJECT_ID``), so the memory
tools have something to read.

``mia demo`` seeds the puzzle game with the ``overview`` and ``ads`` hubs, one topic note the ``ads`` hub
links to, and three runlog entries; the other demo projects stay empty. Every note is written through
``MemoryService`` (the one write pipeline, ADR-0054) as a system write, so the seed passes the same kind,
budget and screening checks as any other write. A project that already has notes is left as it is, so a
second ``mia demo`` changes nothing. The text is invented and states no figure (U-01).
"""

from datetime import datetime
from typing import Final

from sqlalchemy import Engine

from mia.demo.identity import ADS_PROJECT_ID, PROJECT_NAMES
from mia.memory.service import MemoryService
from mia.memory.store import NoteContent, WriteMeta

__all__ = ["DEMO_MEMORY_PROJECT", "seed_memory"]

DEMO_MEMORY_PROJECT: Final = ADS_PROJECT_ID
_APP: Final = PROJECT_NAMES[0]
_META: Final = WriteMeta(
    author_kind="system", client_name="MIA demo", reason="demo seed", sources=("mia demo",)
)
_TOPIC: Final = "campaign-naming"

_NOTES: Final[tuple[tuple[str, NoteContent], ...]] = (
    (
        _TOPIC,
        NoteContent(
            kind="topic",
            title="Campaign naming",
            summary=f"How {_APP} campaigns are named on every ad network",
            body=(
                "# Campaign naming\n\n## Facts\n\n"
                "- Names follow `<network>-<country>-<goal>-<start month>`, for example"
                " `meta-us-installs-2025-10`.\n"
                "- Test campaigns end in `-test` and are left out of comparisons.\n\n"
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
                "## Campaign structure and naming\n\n- One campaign per network, country and goal; see"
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
_RUNLOG: Final[tuple[tuple[str, tuple[str, ...]], ...]] = (
    ("wrote the overview from the owner's description of the app", ("overview",)),
    ("noted the campaign naming scheme the owner uses", (_TOPIC,)),
    ("recorded the ad networks and the country split", ("ads",)),
)


def seed_memory(engine: Engine, *, now: datetime) -> int:
    """Seed the demo notes of the puzzle game; returns the notes created (0 when it already has some)."""
    service = MemoryService(engine)
    if service.store.list(DEMO_MEMORY_PROJECT, include_archived=True):
        return 0
    for slug, content in _NOTES:
        service.create(DEMO_MEMORY_PROJECT, slug, content, _META, now=now)
    for text, refs in _RUNLOG:
        service.log(DEMO_MEMORY_PROJECT, text, refs, _META, now=now)
    return len(_NOTES) + 1
