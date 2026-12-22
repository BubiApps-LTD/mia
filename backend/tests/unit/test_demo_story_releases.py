# SPDX-License-Identifier: AGPL-3.0-only

"""Acceptance test for P22.03 (G-05): store builds and releases for every demo app.

``mia demo --end 2026-09-30`` + ``mia rebuild-warehouse``, then ``hist.app_builds`` is read like any
connector's data. Expected values are the seeded schedule of docs/research/public-readiness-2026-12/
demo-story.md §1.2 (the recipe app's builds 52, 55, 58, 59 and version codes 41000, 41102, 41200, 41201 with
the staged Play rollout) and §2 S6 (the habit app's iOS 3.8.0 first seen on 2026-09-24), written here from the
spec, never read back from MIA's output (U-01). ``repo_commit`` is NULL in every row (V-07).
"""

from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import duckdb
import pytest

from mia import cli
from mia.demo.identity import ADS_PROJECT_ID, REFUND_PROJECT_ID, STORY_PROJECT_ID
from mia.lake import LakeWriter

RECIPE_VERSIONS = {"4.10.0", "4.11.2", "4.12.0", "4.12.1"}
RECIPE_BUILDS = {"52", "55", "58", "59"}
RECIPE_CODES = {"41000", "41102", "41200", "41201"}


@dataclass
class Demo:
    folder: Path
    db: duckdb.DuckDBPyConnection

    def rows(self, sql: str, params: list[Any] | None = None) -> list[tuple[Any, ...]]:
        return self.db.execute(sql, params).fetchall()


@pytest.fixture(scope="module")
def demo(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Demo]:
    folder = tmp_path_factory.mktemp("demo-releases")
    assert cli.main(["demo", "--data-dir", str(folder), "--end", "2026-09-30"]) == 0
    assert cli.main(["rebuild-warehouse", "--data-dir", str(folder)]) == 0
    db = duckdb.connect(str(folder / "mia.duckdb"), read_only=True)
    try:
        yield Demo(folder, db)
    finally:
        db.close()


def _at(day: str, hour: int = 6) -> datetime:
    return datetime.fromisoformat(day).replace(hour=hour, tzinfo=UTC)


def test_the_staged_play_rollout_has_its_two_versions(demo: Demo) -> None:
    rows = demo.rows(
        "SELECT release_state, user_fraction, valid_from, valid_to, version FROM hist.app_builds"
        " WHERE project_id = $1 AND source = 'google_play' AND track = 'production' AND build = '41200'"
        " ORDER BY valid_from",
        [STORY_PROJECT_ID],
    )
    assert len(rows) == 2
    (staged, fraction, since, until, version), (done, rest, then, _, _) = rows
    assert (staged, fraction, version) == ("inProgress", Decimal("0.2"), "4.12.0")
    assert since == _at("2026-08-18")
    assert until == then == _at("2026-08-21")
    assert (done, rest) == ("completed", None)


def test_production_holds_exactly_the_story_versions_and_internal_rows_exist(demo: Demo) -> None:
    play = demo.rows(
        "SELECT DISTINCT version, build FROM hist.app_builds"
        " WHERE project_id = $1 AND source = 'google_play' AND track = 'production'",
        [STORY_PROJECT_ID],
    )
    assert {v for v, _ in play} == RECIPE_VERSIONS
    assert {b for _, b in play} == RECIPE_CODES
    internal = demo.rows(
        "SELECT version, min(valid_from) FROM hist.app_builds"
        " WHERE project_id = $1 AND source = 'google_play' AND track = 'internal' GROUP BY version",
        [STORY_PROJECT_ID],
    )
    # each version on the internal track the day of its release commit (demo-story §1.2)
    assert dict(internal) == {
        "4.10.0": _at("2026-05-08"),
        "4.11.2": _at("2026-07-02"),
        "4.12.0": _at("2026-08-13"),
        "4.12.1": _at("2026-09-09"),
    }
    ios = demo.rows(
        "SELECT version, build, min(valid_from) FILTER (WHERE release_state = 'READY_FOR_SALE'),"
        " min(uploaded_at) FROM hist.app_builds WHERE project_id = $1 AND source = 'app_store_connect'"
        " GROUP BY version, build",
        [STORY_PROJECT_ID],
    )
    assert {(v, b) for v, b, _, _ in ios} == {
        ("4.10.0", "52"),
        ("4.11.2", "55"),
        ("4.12.0", "58"),
        ("4.12.1", "59"),
    }
    live = {v: first for v, _, first, _ in ios}
    assert live == {
        "4.10.0": _at("2026-05-11"),
        "4.11.2": _at("2026-07-06"),
        "4.12.0": _at("2026-08-17"),
        "4.12.1": _at("2026-09-11"),
    }
    assert {v: up.date().isoformat() for v, _, _, up in ios} == {
        "4.10.0": "2026-05-08",
        "4.11.2": "2026-07-02",
        "4.12.0": "2026-08-13",
        "4.12.1": "2026-09-09",
    }
    assert {b for _, b, _, _ in ios} == RECIPE_BUILDS


def test_every_demo_app_has_releases_and_no_row_names_a_commit(demo: Demo) -> None:
    per_app = demo.rows(
        "SELECT project_id, source, count(DISTINCT version) FROM hist.app_builds"
        " WHERE track IS NULL OR track = 'production' GROUP BY ALL"
    )
    counts = {(p, s): n for p, s, n in per_app}
    for project in (ADS_PROJECT_ID, REFUND_PROJECT_ID, STORY_PROJECT_ID):
        for source in ("app_store_connect", "google_play"):
            assert counts.get((project, source), 0) >= 4, (project, source)
    assert demo.rows("SELECT count(*) FROM hist.app_builds WHERE project_id IS NULL") == [(0,)]
    # V-07: the demo apps are built outside Xcode Cloud; no source names the commit
    assert demo.rows("SELECT count(*) FROM hist.app_builds WHERE repo_commit IS NOT NULL") == [(0,)]


def test_habit_ios_3_8_0_is_first_seen_on_sep_24(demo: Demo) -> None:
    rows = demo.rows(
        "SELECT min(valid_from) FROM hist.app_builds WHERE project_id = $1 AND source = 'app_store_connect'"
        " AND version = '3.8.0' AND release_state = 'READY_FOR_SALE'",
        [REFUND_PROJECT_ID],
    )
    assert rows == [(_at("2026-09-24"),)]
    # last week (2026-09-21…27) the habit app's Android production track did not change (story S6)
    changed = demo.rows(
        "SELECT count(*) FROM hist.app_builds WHERE project_id = $1 AND source = 'google_play'"
        " AND track = 'production' AND valid_from >= $2 AND valid_from < $3",
        [REFUND_PROJECT_ID, _at("2026-09-21", 0), _at("2026-09-28", 0)],
    )
    assert changed == [(0,)]


def test_a_second_demo_writes_no_new_builds_or_releases_file(demo: Demo) -> None:
    lake = LakeWriter(demo.folder / "lake")

    def files() -> list[tuple[str, int]]:
        return sorted(
            (p.pull_id, len(p.files)) for stream in ("builds", "releases") for p in lake.pulls(stream=stream)
        )

    before = files()
    assert before
    # the last snapshot of each store account repeats the one before it: recorded, no file (V-08)
    for stream in ("builds", "releases"):
        last = max(lake.pulls(stream=stream), key=lambda p: (p.pulled_at, p.pull_id))
        assert last.status == "unchanged"
        assert last.files == ()
    assert cli.main(["demo", "--data-dir", str(demo.folder), "--end", "2026-09-30"]) == 0
    assert files() == before
