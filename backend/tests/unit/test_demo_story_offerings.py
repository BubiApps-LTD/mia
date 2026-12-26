# SPDX-License-Identifier: AGPL-3.0-only

"""Acceptance test for P22.02 (G-06): RevenueCat offerings in the demo and the habit app's refund spike.

``mia demo --end 2026-09-30`` + ``mia rebuild-warehouse`` and then read ``hist.offerings`` and
``core.products`` like any connector's data; the refund figures come from the known truths' realised counts
(the generator's seeded draws), never from MIA (U-01). docs/research/public-readiness-2026-12/demo-story.md
§2 S4 holds the seeded parameters.
"""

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
from mia.demo.identity import REFUND_PROJECT_ID, STORY_PROJECT_ID, build_identity, product_prefix
from mia.demo.truths import KnownTruths, loads_known_truths
from mia.lake import LakeWriter


@dataclass
class Demo:
    folder: Path
    truths: KnownTruths
    db: duckdb.DuckDBPyConnection

    def rows(self, sql: str, params: list[Any] | None = None) -> list[tuple[Any, ...]]:
        return self.db.execute(sql, params).fetchall()


@pytest.fixture(scope="module")
def demo(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Demo]:
    folder = tmp_path_factory.mktemp("demo-offerings")
    assert cli.main(["demo", "--data-dir", str(folder), "--end", "2026-09-30"]) == 0
    assert cli.main(["rebuild-warehouse", "--data-dir", str(folder)]) == 0
    truths = loads_known_truths((folder / TRUTHS_FILE).read_text(encoding="utf-8"), build_identity())
    db = duckdb.connect(str(folder / "mia.duckdb"), read_only=True)
    try:
        yield Demo(folder, truths, db)
    finally:
        db.close()


def test_habit_offering_changes_once_and_recipe_offering_stays(demo: Demo) -> None:
    change = date.fromisoformat(demo.truths.stories["refunds"]["offering_change_date"])
    assert change == date(2026, 9, 1)
    habit = demo.rows(
        "SELECT DISTINCT valid_from FROM hist.offerings WHERE project_id = $1 ORDER BY 1", [REFUND_PROJECT_ID]
    )
    assert len(habit) == 2
    assert habit[1][0].date() == change
    current = demo.rows(
        "SELECT DISTINCT offering_lookup_key FROM hist.offerings"
        " WHERE project_id = $1 AND is_current AND valid_to = 'infinity'",
        [REFUND_PROJECT_ID],
    )
    assert current == [("annual_first",)]
    first = demo.rows(
        "SELECT package_lookup_key, package_position FROM hist.offerings"
        " WHERE project_id = $1 AND offering_lookup_key = 'annual_first' AND valid_to = 'infinity'",
        [REFUND_PROJECT_ID],
    )
    assert {r[0] for r in first} == {"$rc_annual"}
    assert {r[1] for r in first} == {0}
    recipe = demo.rows(
        "SELECT DISTINCT valid_from FROM hist.offerings WHERE project_id = $1", [STORY_PROJECT_ID]
    )
    assert len(recipe) == 1
    packages = demo.rows(
        "SELECT DISTINCT offering_lookup_key, is_current, package_lookup_key, package_position"
        " FROM hist.offerings WHERE project_id = $1 ORDER BY package_position",
        [STORY_PROJECT_ID],
    )
    assert packages == [("default", True, "$rc_annual", 0), ("default", True, "$rc_monthly", 1)]


def test_core_products_show_both_store_identifiers_and_the_trial(demo: Demo) -> None:
    prefix = product_prefix(STORY_PROJECT_ID)
    rows = {
        (store, sid): trial
        for store, sid, trial in demo.rows(
            "SELECT store, store_product_id, trial_period FROM core.products WHERE project_id = $1",
            [STORY_PROJECT_ID],
        )
    }
    assert rows[("app_store", f"{prefix}_annual")] == "P7D"
    assert rows[("play_store", f"{prefix}_annual:annual-p1y")] == "P7D"
    assert rows[("app_store", f"{prefix}_monthly")] is None
    assert rows[("play_store", f"{prefix}_monthly:monthly-p1m")] is None
    habit = {
        sid
        for (sid,) in demo.rows(
            "SELECT store_product_id FROM core.products WHERE project_id = $1", [REFUND_PROJECT_ID]
        )
    }
    assert f"{product_prefix(REFUND_PROJECT_ID)}_annual" in habit


def day(row: dict[str, Any]) -> date:
    return date.fromisoformat(row["purchase_date"])


def _share(rows: list[dict[str, Any]], part: str, whole: str) -> Decimal:
    total = sum(int(r[whole]) for r in rows)
    assert total > 0
    return Decimal(sum(int(r[part]) for r in rows)) / total


def test_annual_refunds_jump_after_the_offering_change(demo: Demo) -> None:
    refunds = demo.truths.stories["refunds"]
    change = date.fromisoformat(refunds["offering_change_date"])
    end = demo.truths.window[1] if demo.truths.window else date(2026, 9, 30)
    daily = [dict(r) for r in refunds["daily"]]
    # only purchases whose 10 refund days end inside the window can show their refund in the lake
    september = [r for r in daily if change <= day(r) <= end - timedelta(days=10)]
    before = [r for r in daily if day(r) < change]
    assert _share(september, "annual_refunds", "annual_purchases") >= Decimal("0.15")
    assert _share(before, "annual_refunds", "annual_purchases") <= Decimal("0.04")
    # the annual share of new iOS purchases rises from 10 % to 45 %
    september_all = [r for r in daily if day(r) >= change]
    assert _share(before, "annual_purchases", "purchases") <= Decimal("0.13")
    assert _share(september_all, "annual_purchases", "purchases") >= Decimal("0.38")
    # and the lake agrees: annual iOS refunds within 10 days of the purchase
    prefix = product_prefix(REFUND_PROJECT_ID)
    lake = demo.rows(
        "SELECT count(*) FROM core.revenue_events AS r JOIN core.revenue_events AS p"
        " ON p.user_key = r.user_key AND p.product_id = r.product_id AND p.event_type = 'initial_purchase'"
        " WHERE r.event_type = 'refund' AND r.project_id = $1 AND r.store = 'app_store'"
        " AND r.product_id = $2 AND r.occurred_at - p.occurred_at <= INTERVAL 10 DAY",
        [REFUND_PROJECT_ID, f"{prefix}_annual"],
    )[0][0]
    assert lake > 0


def test_an_unchanged_offerings_snapshot_writes_no_file(demo: Demo) -> None:
    pulls = LakeWriter(demo.folder / "lake").pulls(stream="offerings")
    by_account: dict[str, list[Any]] = {}
    for p in sorted(pulls, key=lambda p: (p.pulled_at, p.pull_id)):
        by_account.setdefault(p.account_id, []).append(p)
    assert len(by_account) == 3
    for records in by_account.values():
        assert records[-1].status == "unchanged"
        assert records[-1].files == ()
    written = sum(1 for p in pulls if p.status == "written")
    assert written == 4  # one per project, plus the habit app's change
    lake = demo.folder / "lake"
    before = sorted(p.relative_to(lake) for p in lake.rglob("*") if p.is_file())
    assert cli.main(["demo", "--data-dir", str(demo.folder)]) == 0
    after = sorted(p.relative_to(lake) for p in lake.rglob("*") if p.is_file())
    assert before == after
