# SPDX-License-Identifier: AGPL-3.0-only

"""Acceptance test for P22.02 (G-01): the recipe app's trial model and the story calendar.

The test plays the external evaluator: every expected value comes from the seeded parameters of
docs/research/public-readiness-2026-12/demo-story.md §1.2 as the known truths carry them, and every observed
value from the truths' realised counts or the raw rows the generator wrote; nothing here asks MIA (U-01).
"""

import json
from collections import defaultdict
from collections.abc import Iterable
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

import pytest

from mia.demo.generator import DemoWorld, build_world
from mia.demo.identity import STORY_PROJECT_ID, product_prefix
from mia.demo.story import REFERENCE_END, calendar, shift_days
from mia.demo.truths import dumps_known_truths, loads_known_truths

END = REFERENCE_END


@pytest.fixture(scope="module")
def world() -> DemoWorld:
    return build_world(end=END)


@pytest.fixture(scope="module")
def recipe(world: DemoWorld) -> dict[str, Any]:
    # through the file format, as the evaluator reads it
    truths = loads_known_truths(dumps_known_truths(world.truths, world.identity), world.identity)
    return dict(truths.stories["recipe"])


def _d(text: str) -> date:
    return date.fromisoformat(text)


def _sum(rows: Iterable[dict[str, Any]], key: str) -> int:
    return sum(int(r[key]) for r in rows)


def _rows(recipe: dict[str, Any], platform: str, first: date, last: date) -> list[dict[str, Any]]:
    return [
        r for r in recipe["daily"] if r["platform"] == platform and first <= _d(r["install_date"]) <= last
    ]


def _story_events(world: DemoWorld) -> list[dict[str, Any]]:
    rc = world.rc_projects[STORY_PROJECT_ID]
    return [
        r
        for p in world.pulls
        if (p.meta.source, p.meta.stream, p.meta.account_id) == ("revenuecat", "events", rc)
        for r in p.rows
    ]


BEFORE = (date(2026, 7, 6), date(2026, 8, 16))
AFTER = (date(2026, 8, 21), date(2026, 9, 27))


def test_android_trial_starts_per_install_fall_after_the_release(recipe: dict[str, Any]) -> None:
    before = _rows(recipe, "android", *BEFORE)
    after = _rows(recipe, "android", *AFTER)
    rate_before = Decimal(_sum(before, "trial_starts")) / _sum(before, "installs")
    rate_after = Decimal(_sum(after, "trial_starts")) / _sum(after, "installs")
    assert rate_after <= rate_before * Decimal("0.40"), (rate_before, rate_after)  # a fall of >= 60 %
    # the seeded rates themselves say the same (7.0 % -> 2.0 %)
    seeded_before = Decimal(recipe["rates"]["android"]["trial_start_rate"])
    seeded_after = Decimal(recipe["rates"]["android_4_12"]["trial_start_rate"])
    assert seeded_after <= seeded_before * Decimal("0.40")


def test_ios_trial_starts_and_trial_to_paid_stay_flat(recipe: dict[str, Any]) -> None:
    before = _rows(recipe, "ios", *BEFORE)
    after = _rows(recipe, "ios", *AFTER)
    rate_before = Decimal(_sum(before, "trial_starts")) / _sum(before, "installs")
    rate_after = Decimal(_sum(after, "trial_starts")) / _sum(after, "installs")
    assert abs(rate_after - rate_before) <= rate_before * Decimal("0.10"), (rate_before, rate_after)
    # trial-to-paid: only trials whose 7 days end inside the window can convert in the lake
    last_full = END - timedelta(days=8)
    for platform in ("ios", "android"):
        first = _rows(recipe, platform, *BEFORE)
        second = _rows(recipe, platform, AFTER[0], min(AFTER[1], last_full))
        paid_before = Decimal(_sum(first, "trial_converts")) / _sum(first, "trial_starts")
        paid_after = Decimal(_sum(second, "trial_converts")) / _sum(second, "trial_starts")
        assert abs(paid_after - paid_before) <= Decimal("0.04"), (platform, paid_before, paid_after)


def test_daily_installs_are_the_stores_first_time_installs(world: DemoWorld, recipe: dict[str, Any]) -> None:
    # J-06: the denominator is the stores' first-time installs, and the trial source is RevenueCat
    seeded: dict[tuple[date, str], int] = defaultdict(int)
    platform = {a.app_id: a.platform for a in world.identity.apps if a.project_id == STORY_PROJECT_ID}
    for t in world.truths.installs:
        if t.app_id in platform:
            seeded[(t.install_date, platform[t.app_id])] += t.count
    realised: dict[tuple[date, str], int] = defaultdict(int)
    for r in recipe["daily"]:
        realised[(_d(r["install_date"]), r["platform"])] += int(r["installs"])
    assert {k: v for k, v in realised.items() if v} == {k: v for k, v in seeded.items() if v}
    assert recipe["trial_start_source"] == "revenuecat/events"
    assert "first-time" in recipe["install_denominator"]
    assert not any("revenuecat installs" in k.lower().replace("_", " ") for k in recipe)


def test_rollout_days_give_about_a_fifth_of_android_installs_4_12_0(recipe: dict[str, Any]) -> None:
    for day in (date(2026, 8, 18), date(2026, 8, 19), date(2026, 8, 20)):
        rows = _rows(recipe, "android", day, day)
        total = _sum(rows, "installs")
        new = _sum((r for r in rows if r["app_version"] == "4.12.0"), "installs")
        assert total > 0
        assert Decimal("0.15") <= Decimal(new) / total <= Decimal("0.25"), (day, new, total)
    assert {r["app_version"] for r in _rows(recipe, "android", date(2026, 8, 21), date(2026, 9, 9))} == {
        "4.12.0"
    }


def test_products_carry_the_store_identifiers_and_the_trial(world: DemoWorld, recipe: dict[str, Any]) -> None:
    prefix = product_prefix(STORY_PROJECT_ID)
    by_key = {(p["plan"], p["store"]): p for p in recipe["products"]}
    assert by_key[("annual", "play_store")]["store_identifier"] == f"{prefix}_annual:annual-p1y"
    assert by_key[("monthly", "play_store")]["store_identifier"] == f"{prefix}_monthly:monthly-p1m"
    assert by_key[("annual", "app_store")]["store_identifier"] == f"{prefix}_annual"
    assert ":" not in by_key[("monthly", "app_store")]["store_identifier"]
    rc = world.rc_projects[STORY_PROJECT_ID]
    scanned = {
        (r["app_type"], r["store_identifier"]): r
        for p in world.pulls
        if (p.meta.source, p.meta.stream, p.meta.account_id) == ("revenuecat", "products", rc)
        for r in p.rows
        if r.get("store_identifier")
    }
    for (plan, store), product in by_key.items():
        row = scanned[(store, product["store_identifier"])]
        assert row["trial_duration"] == ("P7D" if plan == "annual" else None), (plan, store)
        assert row["subscription_duration"] == ("P1Y" if plan == "annual" else "P1M")
    # the events feed of an Android purchase carries the long identifier (RevenueCat's webhook format)
    play_products = {e["product_id"] for e in _story_events(world) if e["store"] == "play_store"}
    assert play_products == {f"{prefix}_annual:annual-p1y", f"{prefix}_monthly:monthly-p1m"}


def test_trial_events_follow_the_seeded_lifecycle(world: DemoWorld) -> None:
    events = _story_events(world)
    starts = [e for e in events if e["event_type"] == "trial_start"]
    assert starts
    assert all(e["price"] == 0 for e in starts)
    by_user = {(e["app_user_id"], e["store"]): e for e in starts if e["app_user_id"]}
    converts = [e for e in events if e["event_type"] == "trial_convert"]
    assert converts
    for e in converts:
        start = by_user.get((e["app_user_id"], e["store"])) if e["app_user_id"] else None
        if start is None:
            continue
        assert e["occurred_at"] - start["occurred_at"] == timedelta(days=7)
        assert e["price"] > 0
    matched = sum(1 for e in converts if e["app_user_id"] and (e["app_user_id"], e["store"]) in by_user)
    assert matched >= len(converts) * 0.9
    # the first moment is install time plus 2 minutes to 3 hours
    for e in starts:
        gap = e["occurred_at"] - e["first_seen_at"]
        assert timedelta(minutes=2) <= gap <= timedelta(hours=3)
    missing = sum(1 for e in starts if e["app_user_id"] is None) / len(starts)
    assert 0.02 <= missing <= 0.04, missing
    kinds = {e["event_type"] for e in events}
    assert {"trial_start", "trial_convert", "cancellation", "expiration", "initial_purchase"} <= kinds


def test_other_apps_keep_the_flat_revenue_model(world: DemoWorld) -> None:
    # the story draws from its own random stream; the other apps keep purchases, renewals and refunds
    story_rc = world.rc_projects[STORY_PROJECT_ID]
    kinds = {
        r["event_type"]
        for p in world.pulls
        if (p.meta.source, p.meta.stream) == ("revenuecat", "events") and p.meta.account_id != story_rc
        for r in p.rows
    }
    assert kinds == {"initial_purchase", "renewal", "refund"}


# --- window cases -------------------------------------------------------------------------------------------


def _story_dates(stories: dict[str, Any]) -> list[date]:
    out: list[date] = []

    def walk(node: object, key: str = "") -> None:
        if isinstance(node, dict):
            for k, v in node.items():
                if k != "daily":
                    walk(v, k)
        elif isinstance(node, list):
            for v in node:
                walk(v, key)
        elif isinstance(node, str) and (key.endswith("_date") or key == "from_date"):
            out.append(date.fromisoformat(node))

    walk(stories)
    return out


def test_story_dates_move_with_the_window_in_whole_weeks(world: DemoWorld) -> None:
    reference = _story_dates(dict(world.truths.stories))
    assert reference
    assert date(2026, 8, 18) in reference  # the rollout start of the research table
    assert date(2026, 9, 1) in reference  # the offering change
    later = build_world(end=date(2026, 10, 7))
    assert _story_dates(dict(later.truths.stories)) == [d + timedelta(days=7) for d in reference]
    same = build_world(end=date(2026, 10, 3))
    assert _story_dates(dict(same.truths.stories)) == reference
    assert shift_days(date(2026, 9, 29)) == -7
    assert calendar(date(2026, 10, 7)).rollout_from == date(2026, 8, 25)


def test_a_window_shorter_than_the_story_writes_no_story() -> None:
    short = build_world(end=END, months=3)
    assert short.truths.stories == {}
    assert not [p for p in short.pulls if p.meta.stream == "offerings"]
    text = dumps_known_truths(short.truths, short.identity)
    assert json.loads(text)["stories"] == {}
