# SPDX-License-Identifier: AGPL-3.0-only

"""P14.25: GA4's user metrics and funnel rows are documented where agents read them (catalog only, U-01).

- activeUsers counts only users GA4 counts as active (an engaged session, first_open/first_visit,
  user_engagement or engagement_time_msec); an event logged without engagement (purchase sent server-side)
  shows activeUsers 0 while totalUsers counts every user who logged it.
- Funnel rows with a breakdown include GA4's RESERVED_TOTAL rows; GA4 types every funnel metric TYPE_INTEGER.
- The activeUsers pitfall is tagged with metric and value, so the targeted caveat footer quotes it.
"""

import pytest

from mia.warehouse import catalog_dir, load_catalog
from mia.warehouse.catalog import Dataset

TABLES = ("core.ga4_report_rows", "hist.ga4_report_rows_versions")


@pytest.fixture(scope="module")
def catalog() -> dict[str, Dataset]:
    return dict(load_catalog(catalog_dir()).datasets)


@pytest.mark.parametrize("table", TABLES)
def test_ga4_user_metric_semantics_are_documented(catalog: dict[str, Dataset], table: str) -> None:
    dataset = catalog[table]
    users = [p for p in dataset.pitfalls if "totalUsers" in p and "activeUsers" in p and "engag" in p]
    assert users, table
    assert all({"metric", "value"} <= set(dataset.tags_of(p)) for p in users), table
    assert any("RESERVED_TOTAL" in p for p in dataset.pitfalls), table
    assert any("TYPE_INTEGER" in p and "metric_type" in p for p in dataset.pitfalls), table


@pytest.mark.parametrize("table", TABLES)
def test_older_events_daily_days_say_totalusers_is_absent_not_estimated(
    catalog: dict[str, Dataset], table: str
) -> None:
    assert any("totalUsers" in p and "events_daily" in p and "no totalUsers row" in p
               for p in catalog[table].pitfalls), table  # fmt: skip
