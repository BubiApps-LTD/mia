# SPDX-License-Identifier: AGPL-3.0-only

"""P14.09: the RevenueCat raw views are catalogued and their read-marker rows are explained.

A fixture scan of the documented sample writes the per-customer streams with marker rows (a customer read in
full without any item, only ``customer_id`` set). Agents read those rows as a parse failure because raw
views had no catalog. Now ``warehouse/catalog/raw/revenuecat__<stream>.yaml`` documents every declared
RevenueCat stream: description, grain, keys, replacement rule, pitfalls and every column, served by
``catalog_list``/``catalog_describe`` like the other layers, and ``publish_catalog`` holds a documented raw
view to its file.
"""

import shutil
from collections.abc import Iterator
from pathlib import Path
from typing import Any, cast

import duckdb
import pytest

from mia.connectors.base import make_client
from mia.connectors.base.recorder import ReplayTransport, load_fixture
from mia.connectors.revenuecat import RevenueCatConnector
from mia.lake.writer import LakeWriter
from mia.mcp.reader import Caller, ReadService
from mia.mcp.sandbox.runner import Worker
from mia.state import open_state, state_path
from mia.state.generations import PUBLISHED_DIR, GenerationStore, generation_file
from mia.supervisor import QueryError, QueryResult
from mia.warehouse import catalog_dir, load_catalog, load_models, rebuild_warehouse
from mia.warehouse.catalog import Catalog, CatalogError, publish_catalog
from mia.warehouse.graph import models_dir
from mia.warehouse.raw import declared_raw_schemas

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "connectors" / "revenuecat" / "proj1ab2c3d4.json"
PROJECT = "proj1ab2c3d4"
CREDENTIAL = {"secret_key": "sk_fixture_not_a_real_key"}
MARKER_KEYS = {"purchases": "purchase_id", "subscriptions": "subscription_id", "customer_attributes": "name"}


class _FileWorker:
    def __init__(self, path: Path) -> None:
        self._path = path
        self._conn = duckdb.connect(str(path), read_only=True)

    def query(self, sql: str, *, max_rows: int = 10_000, **_: Any) -> QueryResult:
        try:
            cur = self._conn.execute(sql)
        except duckdb.Error as exc:
            raise QueryError(type(exc).__name__, str(exc)) from exc
        rows = cur.fetchmany(max_rows + 1)
        return QueryResult(
            tuple(d[0] for d in cur.description), tuple(rows[:max_rows]), len(rows) > max_rows, self._path
        )


@pytest.fixture(scope="module")
def site(tmp_path_factory: pytest.TempPathFactory) -> Iterator[dict[str, Any]]:
    import asyncio

    folder = tmp_path_factory.mktemp("raw-catalog")
    connector = RevenueCatConnector(CREDENTIAL)
    client = make_client(connector.egress_domains, ReplayTransport(load_fixture(FIXTURE)))
    asyncio.run(connector.pull_to_lake(client, LakeWriter(folder / "lake"), PROJECT))
    engine = open_state(state_path(folder))
    target = folder / "mia.duckdb"
    rebuild_warehouse(folder / "lake", target, load_models(models_dir()), load_catalog(catalog_dir()))
    published = folder / PUBLISHED_DIR / generation_file(1)
    published.parent.mkdir(exist_ok=True)
    shutil.copyfile(target, published)
    GenerationStore(engine).record_and_switch(1, published.stat().st_size)
    worker = _FileWorker(published)
    try:
        yield {
            "reader": ReadService(lambda: engine, lambda: cast("Worker", worker)),
            "caller": Caller("tok_all", ("read",), None),
            "published": published,
        }
    finally:
        engine.dispose()


def test_purchases_raw_view_explains_its_marker_rows(site: dict[str, Any]) -> None:
    with duckdb.connect(str(site["published"]), read_only=True) as conn:
        markers = conn.execute(
            "SELECT count(*) FROM raw.revenuecat__purchases WHERE purchase_id IS NULL"
        ).fetchone()
    assert markers is not None
    assert markers[0] > 0  # the sample has customers without a one-time purchase

    described = site["reader"].catalog_describe(site["caller"], "raw.revenuecat__purchases")
    assert described["description"]
    assert described["grain"]
    assert "customer_id" in described["keys"]
    assert "replace_scope [account, customer_id]" in described["restatement_window"]
    pitfalls = " ".join(described["pitfalls"])
    assert "purchase_id IS NOT NULL" in pitfalls
    assert "read marker" in pitfalls
    assert "non-subscription" in pitfalls
    assert all(c["description"] for c in described["columns"]), described["columns"]
    for stream, key in MARKER_KEYS.items():
        found = site["reader"].catalog_describe(site["caller"], f"raw.revenuecat__{stream}")
        assert f"{key} IS NOT NULL" in " ".join(found["pitfalls"]), stream


def test_catalog_list_documents_every_revenuecat_raw_view(site: dict[str, Any]) -> None:
    listed = {t["table"]: t for t in site["reader"].catalog_list(site["caller"], layer="raw")["tables"]}
    streams = sorted(v for v in declared_raw_schemas() if v.startswith("revenuecat__"))
    assert streams
    for view in streams:
        entry = listed[f"raw.{view}"]
        assert "undocumented" not in entry["description"], view
        assert entry["grain"], view
        assert entry["restatement_window"], view
        assert entry["in_generation"] is True, view


def test_every_declared_revenuecat_stream_has_every_column_documented(site: dict[str, Any]) -> None:
    with duckdb.connect(str(site["published"]), read_only=True) as conn:
        rows = conn.execute("SELECT dataset FROM meta.datasets WHERE layer = 'raw'").fetchall()
        datasets = {r[0] for r in rows}
        documented = {
            (r[0], r[1]) for r in conn.execute("SELECT dataset, column_name FROM meta.columns").fetchall()
        }
        built = conn.execute(
            "SELECT table_name, column_name FROM duckdb_columns() WHERE schema_name = 'raw'"
            " AND table_name LIKE 'revenuecat\\_\\_%' ESCAPE '\\'"
        ).fetchall()
    for view in (v for v in declared_raw_schemas() if v.startswith("revenuecat__")):
        assert f"raw.{view}" in datasets, view
    missing = sorted(f"{t}.{c}" for t, c in built if (f"raw.{t}", c) not in documented)
    assert missing == []


def test_a_documented_raw_view_with_an_undocumented_column_is_refused() -> None:
    catalog = load_catalog(catalog_dir())
    with duckdb.connect() as conn:
        conn.execute("CREATE SCHEMA raw")
        conn.execute("CREATE VIEW raw.revenuecat__products AS SELECT 'p' AS product_id, 1 AS surprise")
        # an undocumented raw view is not refused yet (P14.19)
        conn.execute("CREATE VIEW raw.other__stream AS SELECT 1 AS anything")
        raw_only = Catalog({k: v for k, v in catalog.datasets.items() if k.startswith("raw.")})
        with pytest.raises(CatalogError) as refused:
            publish_catalog(conn, raw_only)
    problems = " ".join(refused.value.problems)
    assert "raw.revenuecat__products.surprise is not documented" in problems
    assert "raw.other__stream" not in problems
