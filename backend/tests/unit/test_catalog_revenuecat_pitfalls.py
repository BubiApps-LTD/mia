# SPDX-License-Identifier: AGPL-3.0-only

"""P14.14: the RevenueCat values that look odd are documented where agents read them (catalog only, U-01).

- core.customers.first_seen_at is RevenueCat's earliest date, which can be an App Store install date from the
  receipt: Apple's sandbox/TestFlight receipts carry the placeholder 2013-08-01 07:00 UTC.
- core.products durations are NULL for more than one-time products (App Store grace period, unsynced period).
- core.vendor_charts names the charts that overlap and the chart that answers conversion to paying.
- test_store products (RevenueCat Test Store) are named in core.products, hist.offerings and
  core.subscriptions.
"""

import hashlib
import re

import duckdb
import pytest

from mia.mcp.sandbox.compiler import Relations, Scope, compile_query
from mia.mcp.sandbox.exposure import Exposure, Policy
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


def test_subscription_status_is_served_as_of_the_read(catalog: dict[str, Dataset]) -> None:
    """P15.12: status, gives_access and the period columns are RevenueCat's values at pulled_at (the
    customer's last complete read), never recomputed by MIA (U-01). A pitfall tagged with status names
    pulled_at and current_period_ends_at, sql_query's targeted footer quotes it for a status count, and no
    pitfall claims the state is 'at most a day old' without pointing at scan_coverage."""
    from datetime import UTC, datetime

    from mia.mcp import reader
    from mia.mcp.provenance import build_provenance
    from mia.mcp.sandbox.compiler import Relations, Scope, compile_query

    table = "core.subscriptions"
    shipped = catalog[table]
    tagged = [p for p in shipped.pitfalls if "status" in shipped.tags_of(p)]
    assert tagged, "no core.subscriptions pitfall is tagged with status"
    [status_note] = [
        p for p in tagged if "pulled_at" in p and "current_period_ends_at" in p and "report those rows" in p
    ]
    assert any("SELECT status" in p and "pulled_at" in p for p in tagged), "no status-count recipe"
    assert {"gives_access", "current_period_ends_at"} <= set(shipped.tags_of(status_note))
    for pitfall in shipped.pitfalls:
        assert "at most a day old" not in pitfall or "scan_coverage" in pitfall, pitfall

    columns = [c.name for c in shipped.columns]
    meta_dataset = reader.Dataset(
        table,
        "core",
        shipped.description,
        shipped.grain,
        tuple(shipped.keys),
        tuple(shipped.sources),
        tuple(shipped.join_recipes),
        tuple(shipped.pitfalls),
        None,
        pitfall_tags=tuple(",".join(shipped.tags_of(p)) for p in shipped.pitfalls),
    )
    relations = Relations.from_columns({table: columns})
    meta = reader.GenerationMeta(
        n=1,
        published_at=datetime(2026, 12, 9, 12, tzinfo=UTC),
        columns={table: tuple((c, "VARCHAR") for c in columns)},
        relations=relations,
        datasets={table: meta_dataset},
        catalog_columns={},
        pulls=(),
        account_pulls=(),
    )
    for sql in (
        "SELECT status, count(*) FROM core.subscriptions GROUP BY status",
        "SELECT gives_access, count(*) FROM core.subscriptions GROUP BY gives_access",
    ):
        compiled = compile_query(sql, Scope(None, portfolio=True), relations)
        provenance = build_provenance(
            compiled.relations, reader.FreshnessLookup(meta, None), referenced=compiled.columns_of()
        )
        assert provenance.quoted is not None
        quoted = [c.text for c, q in zip(provenance.caveats, provenance.quoted, strict=True) if q]
        assert status_note in quoted, sql
        assert "pulled_at" in provenance.footer()


_CUSTOMER_KEY = "raw.revenuecat__customers.customer_id (the user_key of the core tables)"


@pytest.mark.parametrize("table", ["core.transactions", "core.revenue_events"])
def test_coverage_caveat_names_the_customer_key(catalog: dict[str, Dataset], table: str) -> None:
    """P15.16: the coverage caveat sends agents to raw.revenuecat__customers per customer; it names that
    view's key (customer_id) as the core tables' user_key, so an agent never writes user_key on the raw view,
    and the raw view carries the join recipe to the core RevenueCat tables."""
    found = [p for p in catalog[table].pitfalls if "scan_coverage" in p and "partial" in p]
    assert found, table
    assert _CUSTOMER_KEY in found[0], table
    recipes = catalog["raw.revenuecat__customers"].join_recipes
    assert any(
        "raw.revenuecat__customers.customer_id = core.revenue_events.user_key" in r
        and "raw.revenuecat__customers.account_id = core.revenue_events.account_id" in r
        for r in recipes
    ), recipes
    assert any(
        "raw.revenuecat__customers.customer_id = core.transactions.rc_last_seen_app_user_id_alias" in r
        and "raw.revenuecat__customers.account_id = core.transactions.account_id" in r
        for r in recipes
    ), recipes


def test_the_customer_key_join_holds_under_a_hashing_policy(catalog: dict[str, Dataset]) -> None:
    """P15.16: both sides are pseudonymous ids; an installation that hashes them gives the same keyed hash in
    every table (exposure.py), so the join recipe still holds in agent SQL. Asserted through the compiler."""
    key = "5e" * 32
    tables = {
        name: [c.name for c in catalog[name].columns]
        for name in ("raw.revenuecat__customers", "core.revenue_events")
    }
    for name, column in (("raw.revenuecat__customers", "customer_id"), ("core.revenue_events", "user_key")):
        documented = catalog[name].column(column)
        assert documented is not None, (name, column)
        assert documented.pii_class == "pseudonymous_id", (name, column)
    entries = [
        (name, c.name, c.pii_class, "hash" if c.pii_class != "none" else c.mcp_exposure)
        for name in tables
        for c in catalog[name].columns
    ]
    relations = Relations.from_columns(tables, Exposure.from_catalog(entries))
    sql = (
        "select r.customer_id from raw.revenuecat__customers r "
        "join core.revenue_events e on e.user_key = r.customer_id"
    )
    compiled = compile_query(sql, Scope(None, portfolio=True), relations, Policy.of(key, None, True))
    text = compiled.sql
    for column in ("customer_id", "user_key"):
        wrapped = rf"sha256\('{key}' \|\| CAST\({column} AS (?:TEXT|VARCHAR)\)\) AS {column}"
        assert re.search(wrapped, text, re.I), (column, text)
    db = duckdb.connect()
    try:
        db.execute("CREATE SCHEMA raw; CREATE SCHEMA core")
        for name, columns in tables.items():
            db.execute(f"CREATE TABLE {name} ({', '.join(f'{c} VARCHAR' for c in columns)})")
        db.execute("INSERT INTO raw.revenuecat__customers (customer_id, account_id) VALUES ('u-1', 'rc-1')")
        db.execute("INSERT INTO core.revenue_events (user_key, account_id) VALUES ('u-1', 'rc-1')")
        rows = db.execute(text).fetchall()
    finally:
        db.close()
    assert rows == [(hashlib.sha256((key + "u-1").encode("utf-8")).hexdigest(),)]
