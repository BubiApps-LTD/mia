# SPDX-License-Identifier: AGPL-3.0-only

"""P22.08: what ``mia demo`` prints, and the starter questions it shares with ``setup_status`` and the panel.

- With ``--end 2026-09-30`` the output equals the golden file ``backend/tests/fixtures/demo_cli/`` (the data
  folder is written ``<data>``; regenerate with ``MIA_REGENERATE_GOLDEN=1``).
- Another end moves the range line; the two month names follow the shifted story calendar.
- A second run prints ``pulls written: 0`` and says the memory got nothing new.
- No starter question holds a digit (U-01: the questions hold no figure).
"""

import os
import re
from datetime import UTC, date, datetime
from pathlib import Path

import pytest

from mia import cli
from mia.demo.identity import PROJECT_NAMES
from mia.demo.questions import starter_questions
from mia.demo.repo import DEMO_REPO
from mia.demo.window import window_start

GOLDEN = Path(__file__).resolve().parents[1] / "fixtures" / "demo_cli" / "end-2026-09-30.txt"
REGENERATE = os.environ.get("MIA_REGENERATE_GOLDEN") == "1"
TODAY = datetime(2026, 12, 21, 9, 0, tzinfo=UTC)
PUZZLE, HABIT, RECIPE = PROJECT_NAMES


@pytest.fixture(autouse=True)
def _today(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cli, "_utcnow", lambda: TODAY)


def _demo(capsys: pytest.CaptureFixture[str], folder: Path, *extra: str) -> str:
    assert cli.main(["demo", "--data-dir", str(folder), *extra]) == 0
    return capsys.readouterr().out.replace(str(folder), "<data>")


def test_demo_output_equals_the_golden_file(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    out = _demo(capsys, tmp_path / "data", "--end", "2026-09-30")
    if REGENERATE:
        GOLDEN.write_text(out, encoding="utf-8")
    assert out == GOLDEN.read_text(encoding="utf-8")
    # the parts the spec names, so a regenerated golden file cannot drop them
    lines = out.splitlines()
    assert lines[0] == (
        "MIA demo: synthetic data for 3 apps (iOS + Android), 2025-10-01 to 2026-09-30 (UTC), seed 20260101"
    )
    assert f"repository {DEMO_REPO} (local copy)" in out
    assert "GA4" in next(line for line in lines if line.startswith(f"  {RECIPE}"))
    assert re.search(r"^pulls written: [1-9]\d*, already in the lake: 0$", out, re.M)
    assert f"project memory: {PUZZLE} 4 notes, {RECIPE} 1 note" in lines
    assert "known truths (seeded, never computed by MIA): <data>/exports/demo-known-truths.json" in lines
    tail = lines[lines.index("next: mia rebuild-warehouse, then ask your agent:") + 1 :]
    assert [line.strip() for line in tail] == [
        f"{q.text}  ({'all-projects token' if q.needs == 'all_projects' else 'project token'})"
        for q in starter_questions(date(2025, 10, 1), date(2026, 9, 30))
    ]
    assert f"Why did {RECIPE}'s revenue drop since August?" in out
    assert f"Why did {HABIT}'s refunds jump in September?" in out


def test_another_end_moves_the_range_line(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    out = _demo(capsys, tmp_path / "data", "--end", "2026-10-07")
    assert out.splitlines()[0].endswith("2025-10-08 to 2026-10-07 (UTC), seed 20260101")


def test_the_month_names_follow_the_shifted_story_calendar() -> None:
    """The spec's 2026-10-07 shifts the story by one week, which keeps both months (rollout 2026-08-25,
    offering change 2026-09-08); five weeks later both months move (rollout 2026-09-22, change 2026-10-06)."""
    texts = [q.text for q in starter_questions(window_start(date(2026, 10, 7), 12), date(2026, 10, 7))]
    assert f"Why did {RECIPE}'s revenue drop since August?" in texts
    assert f"Why did {HABIT}'s refunds jump in September?" in texts
    texts = [q.text for q in starter_questions(window_start(date(2026, 11, 4), 12), date(2026, 11, 4))]
    assert f"Why did {RECIPE}'s revenue drop since September?" in texts
    assert f"Why did {HABIT}'s refunds jump in October?" in texts


def test_a_second_run_writes_no_pull_and_adds_no_memory(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    folder = tmp_path / "data"
    _demo(capsys, folder, "--end", "2026-09-30")
    again = _demo(capsys, folder)
    assert re.search(r"^pulls written: 0, already in the lake: [1-9]\d*$", again, re.M)
    assert "project memory: nothing added (every demo project already has notes)" in again.splitlines()


def test_questions_hold_no_digit_and_name_their_token() -> None:
    for end in (date(2026, 9, 30), date(2026, 12, 20), date(2027, 3, 3)):
        questions = starter_questions(window_start(end, 12), end)
        assert len(questions) == 6
        for question in questions:
            assert not re.search(r"\d", question.text), question.text
            assert question.needs in ("all_projects", "project")
        assert [q.needs for q in questions].count("all_projects") == 1


def test_a_window_without_the_story_keeps_only_the_puzzle_questions() -> None:
    texts = [q.text for q in starter_questions(date(2026, 9, 1), date(2026, 9, 30))]
    assert texts
    assert all(PUZZLE in t for t in texts)
