# SPDX-License-Identifier: AGPL-3.0-only

"""The demo's starter questions (P22.08): one source for ``mia demo``, ``setup_status`` and the panel.

After a demo load the human gets six questions to ask their agent, one per demo story (demo-story §2 and
§4): the recipe app's revenue (S0, once with an all-projects token, once with a project token), the puzzle
game's ROAS table and pause candidate (S1, S2), the habit app's refund jump (S4) and its last week (S6). The
two month names follow the shifted story calendar (``mia.demo.story.calendar``), so the questions match the
window the demo covers. A window that starts after the story's first date holds no story, so only the
puzzle game's questions remain.

The questions hold no figure and no digit (U-01): MIA plants the story and the agent finds it.
"""

from datetime import date
from typing import Final, Literal

from pydantic import BaseModel, ConfigDict, Field

from mia.demo.identity import PROJECT_NAMES
from mia.demo.story import story_calendar

__all__ = ["Needs", "StarterQuestion", "starter_questions"]

Needs = Literal["all_projects", "project"]
_PUZZLE: Final = PROJECT_NAMES[0]
_HABIT: Final = PROJECT_NAMES[1]
_RECIPE: Final = PROJECT_NAMES[2]


class StarterQuestion(BaseModel):
    """One question the human can paste into their agent after the demo load."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    text: str = Field(description="The question, as the human asks it; it holds no figure.")
    needs: Needs = Field(
        description="The token it needs: all_projects (it compares the demo apps) or project (one app)."
    )


_MONTHS: Final = (
    "January", "February", "March", "April", "May", "June",
    "July", "August", "September", "October", "November", "December",
)  # fmt: skip


def _month(day: date) -> str:
    """The English month name (``strftime("%B")`` follows the process locale)."""
    return _MONTHS[day.month - 1]


def starter_questions(start: date, end: date) -> list[StarterQuestion]:
    """The starter questions for the demo window ``start``..``end`` (both inclusive)."""
    puzzle = [
        StarterQuestion(
            text=f"What's my ROAS by country and platform for {_PUZZLE} over the last ninety days?",
            needs="project",
        ),
        StarterQuestion(text=f"Which {_PUZZLE} campaign should I pause?", needs="project"),
    ]
    cal = story_calendar(start, end)
    if cal is None:
        return puzzle
    return [
        StarterQuestion(text=f"Why is {_RECIPE} earning less than my other apps?", needs="all_projects"),
        StarterQuestion(
            text=f"Why did {_RECIPE}'s revenue drop since {_month(cal.rollout_from)}?", needs="project"
        ),
        *puzzle,
        StarterQuestion(
            text=f"Why did {_HABIT}'s refunds jump in {_month(cal.offering_change)}?", needs="project"
        ),
        StarterQuestion(text=f"What changed in {_HABIT} last week?", needs="project"),
    ]
