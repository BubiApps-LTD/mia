# SPDX-License-Identifier: AGPL-3.0-only

"""P14.14: the RevenueCat values that look odd are documented where agents read them (catalog only, U-01).

- core.customers.first_seen_at is RevenueCat's earliest date, which can be an App Store install date from the
  receipt: Apple's sandbox/TestFlight receipts carry the placeholder 2013-08-01 07:00 UTC.
- core.products durations are NULL for more than one-time products (App Store grace period, unsynced period).
- core.vendor_charts names the charts that overlap and the chart that answers conversion to paying.
- test_store products (RevenueCat Test Store) are named in core.products, hist.offerings and
  core.subscriptions.
"""

import pytest

from mia.warehouse import catalog_dir, load_catalog
from mia.warehouse.catalog import Dataset


@pytest.fixture(scope="module")
def catalog() -> dict[str, Dataset]:
    return dict(load_catalog(catalog_dir()).datasets)


def _column(catalog: dict[str, Dataset], table: str, name: str) -> str:
    column = catalog[table].column(name)
    assert column is not None, (table, name)
    return column.description


def test_customers_first_seen_names_the_install_date_and_the_2013_placeholder(
    catalog: dict[str, Dataset],
) -> None:
    for table in ("core.customers", "raw.revenuecat__customers"):
        assert "install date" in _column(catalog, table, "first_seen_at"), table
        assert any("2013-08-01" in p and "sandbox" in p for p in catalog[table].pitfalls), table


def test_products_grace_period_pitfall(catalog: dict[str, Dataset]) -> None:
    pitfalls = catalog["core.products"].pitfalls
    assert any("grace_period is NULL for App Store products" in p for p in pitfalls)
    assert not any(p.rstrip(".").endswith("NULL for one-time products") for p in pitfalls)
    assert any("period is NULL when RevenueCat has no store duration" in p for p in pitfalls)


def test_vendor_charts_name_overlapping_charts(catalog: dict[str, Dataset]) -> None:
    for table in ("core.vendor_charts", "hist.vendor_charts_versions"):
        pitfalls = catalog[table].pitfalls
        assert any("conversion_to_paying" in p and "actives_new" in p for p in pitfalls), table
        assert any("actives_movement" in p and "churn" in p and "never add" in p for p in pitfalls), table
        assert any("customers_new" in p and "New Customers" in p for p in pitfalls), table


def test_products_document_test_store(catalog: dict[str, Dataset]) -> None:
    assert "test_store" in _column(catalog, "core.products", "store")
    for table in ("core.products", "hist.offerings", "core.subscriptions"):
        assert any("store <> 'test_store'" in p for p in catalog[table].pitfalls), table


@pytest.mark.parametrize("table", ["core.transactions", "core.revenue_events"])
def test_rest_revenue_names_the_bounded_scan_coverage(catalog: dict[str, Dataset], table: str) -> None:
    """P14 review r1: until every customer of a bounded REST scan was read once, the REST rows hold only part
    of the revenue. An always pitfall says so and names where the agent sees the coverage: since P15.11 the
    scan_coverage MIA counts (sync_status and provenance), no longer a SQL rule over details_read."""
    found = [p for p in catalog[table].pitfalls if "scan_coverage" in p and "partial" in p]
    assert found, table
    assert catalog[table].tags_of(found[0]) == ("*",), "the coverage note is table-wide (always)"


@pytest.mark.parametrize("table", ["core.transactions", "hist.transactions_versions"])
def test_only_effective_end_time_holds_the_rest_effective_expiry(
    catalog: dict[str, Dataset], table: str
) -> None:
    """P14 review r2: transactions.sql maps RevenueCat's effective_expires_at to effective_end_time only;
    product_display_name and country_source are NULL on every REST row: no other column claims the expiry."""
    holders = [c.name for c in catalog[table].columns if "effective_expires_at" in c.description]
    assert holders == ["effective_end_time"], (table, holders)
    for name in ("product_display_name", "country_source"):
        assert "NULL for rest" in _column(catalog, table, name), (table, name)


@pytest.mark.parametrize("table", ["core.transactions", "core.revenue_events"])
def test_rest_coverage_pitfall_uses_the_scan_budgets_read_rule(
    catalog: dict[str, Dataset], table: str
) -> None:
    """P14 review r2, changed by P15.11: the agent no longer applies the read rule itself (two readings of
    details_read gave opposite answers); the pitfall sends it to scan_coverage, which MIA counts with
    ``budget.READ_CONDITION``, and says one pull's details_read is not the coverage."""
    [coverage] = [p for p in catalog[table].pitfalls if "scan_coverage" in p and "partial" in p]
    assert "newest customers pull" not in coverage, table
    assert "that night's reads only, not the coverage" in coverage, table


def test_the_read_rule_matches_the_scan_budget() -> None:
    """``READ_CONDITION`` in SQL keeps exactly the rows ``read_history`` counts: true and NULL, not false."""
    import duckdb

    from mia.connectors.revenuecat import budget

    rows = "(VALUES (1, true), (2, false), (3, NULL)) t(k, details_read)"
    with duckdb.connect() as con:
        kept = con.execute(f"SELECT k FROM {rows} WHERE {budget.READ_CONDITION} ORDER BY k").fetchall()  # noqa: S608
    assert kept == [(1,), (3,)]
