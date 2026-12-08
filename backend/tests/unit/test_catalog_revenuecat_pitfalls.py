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
