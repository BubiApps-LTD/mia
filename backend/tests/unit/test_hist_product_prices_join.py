# SPDX-License-Identifier: AGPL-3.0-only

"""Acceptance test for P15.22: store prices state when each scheduled price ends and join RevenueCat
products by key (ADR-0056, U-01, V-07).

- Apple lists every scheduled subscription price of a territory, past ones included, each with only a start
  date. ``hist.product_prices.effective_end_date`` is the store's own end date, else the start of the next
  scheduled price of the same product, territory and offer in the same snapshot. When Apple schedules a new
  price, the previous entry's open version is closed at that snapshot and a new one carries the end.
- ``store_product_ref`` equals RevenueCat's store identifier (``core.products.store_product_id``): the
  product id, plus ``:`` and the base plan for a Play subscription base plan. The catalog's join recipe
  matches every App Store and Play price row of a RevenueCat product in its project.
- The catalog's filter for the price in effect on a day returns one row per country.
"""

import re
from collections.abc import Mapping, Sequence
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import duckdb
import pyarrow as pa
import yaml

from mia.lake import LakeWriter, PullMeta
from mia.mcp.sandbox.compiler import Relations, Scope, compile_query
from mia.mcp.sandbox.exposure import Exposure, Policy
from mia.state.projects import Binding, Connection, Project, ProjectSnapshot
from mia.warehouse.catalog import catalog_dir, load_catalog
from mia.warehouse.graph import load_models, models_dir
from mia.warehouse.raw import declared_raw_schemas, rebuild_warehouse

CREATED = datetime(2026, 1, 1, tzinfo=UTC)
TEAM, APP = "team-synthetic", "1584931234"
DEV, PKG = "5173350473622005701", "com.example.magicweather"
RC = "proj1a2b3c"
SNAPSHOT = ProjectSnapshot(
    projects=(
        Project("prj-weather", "MagicWeather", (), None, None, CREATED),
        Project("prj-other", "Other", (), None, None, CREATED),
    ),
    connections=(
        Connection("conn-asc", "app_store_connect", "account", None, "App Store Connect", "active", None),
        Connection("conn-play", "google_play", "account", None, "Google Play", "active", None),
        Connection("conn-rc", "revenuecat", "project", "prj-weather", "RevenueCat", "active", None),
    ),
    bindings=(
        Binding("prj-weather", "conn-asc", "app_store_connect", "store_app", APP, "manual"),
        Binding("prj-weather", "conn-play", "google_play", "store_app", PKG, "manual"),
        Binding("prj-weather", "conn-rc", "revenuecat", "rc_project", RC, "manual"),
    ),
)
SUB = "sub.monthly"
CATALOG = catalog_dir() / "hist" / "product_prices.yaml"


class Clock:
    def __init__(self) -> None:
        self.now = datetime(2026, 3, 1, 6, tzinfo=UTC)

    def __call__(self) -> datetime:
        self.now += timedelta(hours=1)
        return self.now


def _write(
    writer: LakeWriter, source: str, stream: str, account: str, rows: Sequence[Mapping[str, Any]]
) -> None:
    schema: pa.Schema = declared_raw_schemas()[f"{source}__{stream}"]
    filled = [{f.name: row.get(f.name) for f in schema} for row in rows]
    writer.write_pull(
        PullMeta(source, stream, account), schema, [pa.RecordBatch.from_pylist(filled, schema=schema)]
    )


def _asc(territory: str, start: date | None, amount: str, currency: str) -> dict[str, Any]:
    return {
        "app_id": APP, "product_id": SUB, "product_kind": "AUTO_RENEWABLE_SUBSCRIPTION",
        "territory": territory, "price_point_id": f"pp-{territory}-{amount}",
        "customer_price": Decimal(amount), "proceeds": None, "currency": currency, "start_date": start,
        "end_date": None, "manual": True,
    }  # fmt: skip


def _play(product: str, base_plan: str | None, option: str | None, amount: str) -> dict[str, Any]:
    return {
        "package_name": PKG, "product_id": product, "base_plan_id": base_plan, "purchase_option_id": option,
        "product_kind": "subscription" if base_plan else "one_time", "region_code": "US",
        "price": Decimal(amount), "currency": "USD", "state": "ACTIVE",
    }  # fmt: skip


def _rc(product_id: str, store_identifier: str, app_type: str) -> dict[str, Any]:
    return {
        "product_id": product_id, "store_identifier": store_identifier, "app_type": app_type,
        "app_id": f"app-{app_type}",
        "type": "one_time" if store_identifier == "remove_ads" else "subscription",
        "display_name": store_identifier,
    }  # fmt: skip


def _build(tmp_path: Path) -> tuple[duckdb.DuckDBPyConnection, datetime]:
    lake = tmp_path / "lake"
    writer = LakeWriter(lake, clock=Clock())
    first = [_asc("USA", None, "4.49", "USD"), _asc("USA", date(2026, 2, 1), "5.49", "USD"),
             _asc("DEU", None, "4.49", "EUR")]  # fmt: skip
    _write(writer, "app_store_connect", "price_schedules", TEAM, first)
    _write(
        writer,
        "app_store_connect",
        "price_schedules",
        TEAM,
        [*first, _asc("USA", date(2026, 9, 1), "6.49", "USD")],
    )
    _write(writer, "google_play", "base_plan_prices", DEV, [
        _play("premium", "monthly", None, "4.99"), _play("premium", "annual", None, "39.99"),
        _play("remove_ads", None, "buy", "1.99"),
    ])  # fmt: skip
    _write(writer, "revenuecat", "products", RC, [
        _rc("prod-a", SUB, "app_store"), _rc("prod-b", "premium:monthly", "play_store"),
        _rc("prod-c", "premium:annual", "play_store"), _rc("prod-d", "remove_ads", "play_store"),
    ])  # fmt: skip
    target = tmp_path / "mia.duckdb"
    rebuild_warehouse(lake, target, load_models(models_dir()), load_catalog(catalog_dir()), SNAPSHOT)
    conn = duckdb.connect(str(target), read_only=True)
    second = conn.execute(
        "SELECT max(pulled_at) FROM raw.published_pulls WHERE stream = 'price_schedules'"
    ).fetchone()
    assert second is not None
    return conn, second[0]


def _catalog() -> dict[str, Any]:
    loaded: dict[str, Any] = yaml.safe_load(CATALOG.read_text(encoding="utf-8"))
    return loaded


def _in_effect_filter(day: str) -> str:
    """The catalog's filter for the price in effect on a day, read from the pitfall that states it."""
    texts = [str(p["text"]) for p in _catalog()["pitfalls"]]
    pattern = re.compile(r"`(valid_to = 'infinity' AND [^`]*<day>[^`]*)`")
    found = [str(m.group(1)) for t in texts if (m := pattern.search(t))]
    assert len(found) == 1, texts
    return found[0].replace("<day>", f"DATE '{day}'")


def _rc_recipe() -> str:
    recipes = [r for r in _catalog()["join_recipes"] if "core.products." in r]
    assert len(recipes) == 1, recipes
    return str(recipes[0]).replace("hist.product_prices.", "h.").replace("core.products.", "p.")


def _project_sql(conn: duckdb.DuckDBPyConnection, sql: str, project: str) -> str:
    catalog = conn.execute(
        "SELECT dataset, column_name, pii_class, mcp_exposure FROM meta.columns"
    ).fetchall()
    columns = conn.execute(
        "SELECT table_schema || '.' || table_name, list(column_name ORDER BY ordinal_position) "
        "FROM information_schema.columns WHERE table_schema IN ('core', 'hist', 'link', 'raw', 'meta') "
        "GROUP BY ALL"
    ).fetchall()
    relations = Relations.from_columns(dict(columns), Exposure.from_catalog(catalog))
    return compile_query(sql, Scope(project), relations, Policy(hash_key="k" * 32)).sql


def test_the_price_of_a_revenuecat_product_on_a_day_is_one_row_per_country(tmp_path: Path) -> None:
    conn, second = _build(tmp_path)
    with conn:
        # Apple scheduled 6.49 from 2026-09-01 in snapshot 2: the 5.49 entry's open version is closed there
        assert conn.execute(
            "SELECT valid_to = 'infinity', valid_to, effective_end_date FROM hist.product_prices"
            " WHERE source = 'app_store_connect' AND country = 'US' AND source_start_date = DATE '2026-02-01'"
            " ORDER BY valid_from"
        ).fetchall()[0] == (False, second, None)
        assert conn.execute(
            "SELECT effective_end_date FROM hist.product_prices"
            " WHERE source = 'app_store_connect' AND country = 'US' AND source_start_date = DATE '2026-02-01'"
            " AND valid_from = ?",
            [second],
        ).fetchall() == [(date(2026, 9, 1),)]
        assert conn.execute(
            "SELECT valid_to = 'infinity' FROM hist.product_prices"
            " WHERE source = 'app_store_connect' AND country = 'US' AND source_start_date = DATE '2026-02-01'"
            " ORDER BY valid_from"
        ).fetchall() == [(False,), (True,)]
        assert conn.execute(
            "SELECT valid_to = 'infinity', effective_end_date FROM hist.product_prices"
            " WHERE source = 'app_store_connect' AND country = 'US' AND source_start_date IS NULL"
        ).fetchall() == [(True, date(2026, 2, 1))]
        # the store's own amounts are untouched; Play rows have no store dates
        assert conn.execute(
            "SELECT count(*) FROM hist.product_prices"
            " WHERE source = 'google_play' AND effective_end_date IS NOT NULL"
        ).fetchall() == [(0,)]
        # the catalog's filter for the price in effect on 2026-03-01: one row per country
        in_effect = _in_effect_filter("2026-03-01")
        assert conn.execute(
            f"SELECT country, price FROM hist.product_prices WHERE product_id = ? AND {in_effect} ORDER BY 1",  # noqa: S608
            [SUB],
        ).fetchall() == [("DE", Decimal("4.490000000")), ("US", Decimal("5.490000000"))]
        assert any("'infinity'" in str(p["text"]) for p in _catalog()["pitfalls"])

        # the catalog's recipe from core.products to hist.product_prices, in project scope through the sandbox
        recipe = _rc_recipe()
        joined = f"FROM core.products AS p JOIN hist.product_prices AS h ON {recipe}"
        columns = "p.store_product_id, h.source, h.product_id, h.base_plan_id, h.country, h.price"
        sql = _project_sql(conn, f"SELECT {columns} {joined} WHERE h.valid_to = 'infinity'", "prj-weather")
        rows = conn.execute(sql).fetchall()
        by_product: dict[str, set[tuple[Any, ...]]] = {}
        for store_product_id, *rest in rows:
            by_product.setdefault(store_product_id, set()).add(tuple(rest))
        assert by_product["premium:monthly"] == {("google_play", "premium", "monthly", "US", Decimal("4.99"))}
        assert by_product["premium:annual"] == {("google_play", "premium", "annual", "US", Decimal("39.99"))}
        assert by_product["remove_ads"] == {("google_play", "remove_ads", None, "US", Decimal("1.99"))}
        assert by_product[SUB] == {
            ("app_store_connect", SUB, None, "US", Decimal("4.49")),
            ("app_store_connect", SUB, None, "US", Decimal("5.49")),
            ("app_store_connect", SUB, None, "US", Decimal("6.49")),
            ("app_store_connect", SUB, None, "DE", Decimal("4.49")),
        }
        # no current Play price row is left without its RevenueCat product
        has_product = "EXISTS (SELECT 1 FROM core.products AS p WHERE " + recipe + ")"  # noqa: S608
        play_now = "h.source = 'google_play' AND h.valid_to = 'infinity'"
        unmatched = _project_sql(
            conn,
            " ".join(
                ("SELECT count(*) FROM hist.product_prices AS h WHERE", play_now, "AND NOT", has_product)
            ),
            "prj-weather",
        )
        assert conn.execute(unmatched).fetchall() == [(0,)]
        # another project sees none of these rows
        other = _project_sql(conn, f"SELECT count(*) {joined}", "prj-other")
        assert conn.execute(other).fetchall() == [(0,)]
