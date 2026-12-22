# SPDX-License-Identifier: AGPL-3.0-only

"""Acceptance test for P22.03 (G-02): GA4 ``events_daily`` for the recipe app.

``mia demo --end 2026-09-30`` + ``mia rebuild-warehouse``, then ``core.ga4_report_rows`` is read like any
connector's data. The expected per-user ratios are the seeded values of
docs/research/public-readiness-2026-12/demo-story.md §1.2, written here from the spec; the observed ratios are
computed by this test from GA4's own ``totalUsers`` and ``eventCount`` (MIA computes none, U-01).
"""

import json
from collections import defaultdict
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import duckdb
import pytest

from mia import cli
from mia.demo.generator import TRUTHS_FILE
from mia.demo.identity import STORY_PROJECT_ID, build_identity
from mia.demo.truths import KnownTruths, loads_known_truths
from mia.lake import LakeWriter

# demo-story §1.2: purchase_start / paywall_cta_tap per platform and version group
PURCHASE_START_PER_TAP = {"ios": Decimal("0.85"), "android": Decimal("0.82"), "android_4_12": Decimal("0.30")}
TAPS_PER_USER_ANDROID_4_12 = Decimal("2.6")
EVENTS_PER_USER = Decimal("1.15")


@dataclass
class Demo:
    folder: Path
    truths: KnownTruths
    db: duckdb.DuckDBPyConnection

    def rows(self, sql: str, params: list[Any] | None = None) -> list[tuple[Any, ...]]:
        return self.db.execute(sql, params).fetchall()


@pytest.fixture(scope="module")
def demo(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Demo]:
    folder = tmp_path_factory.mktemp("demo-ga4")
    assert cli.main(["demo", "--data-dir", str(folder), "--end", "2026-09-30"]) == 0
    assert cli.main(["rebuild-warehouse", "--data-dir", str(folder)]) == 0
    truths = loads_known_truths((folder / TRUTHS_FILE).read_text(encoding="utf-8"), build_identity())
    db = duckdb.connect(str(folder / "mia.duckdb"), read_only=True)
    try:
        yield Demo(folder, truths, db)
    finally:
        db.close()


def _events(demo: Demo) -> list[tuple[date, dict[str, str], str, Decimal]]:
    rows = demo.rows(
        "SELECT source_date, dimensions, metric, value FROM core.ga4_report_rows"
        " WHERE report_def_id = 'events_daily' AND project_id = $1",
        [STORY_PROJECT_ID],
    )
    return [(d, json.loads(dims), metric, Decimal(value)) for d, dims, metric, value in rows]


def _group(platform: str, version: str) -> str:
    if platform == "iOS":
        return "ios"
    return "android_4_12" if version.startswith("4.12.") else "android"


def test_every_window_day_has_recipe_rows_and_no_other_project_has_any(demo: Demo) -> None:
    assert demo.truths.window is not None
    start, end = demo.truths.window
    days = {d for d, *_ in _events(demo)}
    assert days == {start + timedelta(days=n) for n in range((end - start).days + 1)}
    projects = demo.rows(
        "SELECT DISTINCT project_id FROM core.ga4_report_rows WHERE report_def_id = 'events_daily'"
    )
    assert projects == [(STORY_PROJECT_ID,)]  # U-09
    tz = demo.rows("SELECT DISTINCT source_tz FROM core.ga4_report_rows")
    assert tz == [("Europe/Istanbul",)]


def test_funnel_ratios_per_platform_and_version_match_the_seeded_values(demo: Demo) -> None:
    users: dict[tuple[str, str], dict[str, Decimal]] = defaultdict(lambda: defaultdict(Decimal))
    counts: dict[tuple[str, str], dict[str, Decimal]] = defaultdict(lambda: defaultdict(Decimal))
    for _, dims, metric, value in _events(demo):
        key = (dims["platform"], dims["appVersion"])
        if metric == "totalUsers":
            users[key][dims["eventName"]] += value
        elif metric == "eventCount":
            counts[key][dims["eventName"]] += value
        elif metric == "activeUsers":
            counts[key][f"active:{dims['eventName']}"] += value
    assert {p for p, _ in users} == {"iOS", "Android"}
    assert {v for _, v in users} >= {"4.10.0", "4.11.2", "4.12.0", "4.12.1"}
    for (platform, version), by_event in users.items():
        taps = by_event["paywall_cta_tap"]
        if taps < 50:
            continue  # a version with a handful of taps (a rollout's first days) says nothing
        ratio = by_event["purchase_start"] / taps
        expected = PURCHASE_START_PER_TAP[_group(platform, version)]
        assert abs(ratio - expected) <= Decimal("0.05"), (platform, version, ratio)
        for event, n in by_event.items():
            assert counts[(platform, version)][f"active:{event}"] == n  # activeUsers = totalUsers
    android_412 = [k for k in users if k[0] == "Android" and k[1].startswith("4.12.")]
    assert android_412
    taps = sum((users[k]["paywall_cta_tap"] for k in android_412), Decimal(0))
    events = sum((counts[k]["paywall_cta_tap"] for k in android_412), Decimal(0))
    assert abs(events / taps - TAPS_PER_USER_ANDROID_4_12) <= Decimal("0.1")
    ios = [k for k in users if k[0] == "iOS"]
    first = sum((users[k]["first_open"] for k in ios), Decimal(0))
    opened = sum((counts[k]["first_open"] for k in ios), Decimal(0))
    assert abs(opened / first - EVENTS_PER_USER) <= Decimal("0.02")


def test_first_open_follows_the_store_first_time_installs(demo: Demo) -> None:
    """``first_open`` is 0.93 x the stores' first-time installs (the known truths' installs)."""
    apps = {a.app_id for a in build_identity().apps if a.project_id == STORY_PROJECT_ID}
    installs = sum(t.count for t in demo.truths.installs if t.app_id in apps)
    opened = sum(
        (
            v
            for _, dims, metric, v in _events(demo)
            if metric == "totalUsers" and dims["eventName"] == "first_open"
        ),
        Decimal(0),
    )
    assert installs > 0
    assert abs(opened / installs - Decimal("0.93")) <= Decimal("0.01")


def test_every_pull_window_is_at_most_31_days(demo: Demo) -> None:
    pulls = LakeWriter(demo.folder / "lake").pulls(stream="events_daily")
    assert len(pulls) >= 12
    for p in pulls:
        assert p.source == "ga4"
        assert p.window_start is not None
        assert p.window_end is not None
        assert (p.window_end - p.window_start).days + 1 <= 31
