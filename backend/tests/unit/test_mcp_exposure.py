# SPDX-License-Identifier: AGPL-3.0-only

"""Acceptance test for P3.09 (S-10, ADR-0023): the exposure policy.

The compiler applies ``pii_class``/``mcp_exposure`` from the catalog and the token's table access in every
scope:

- a ``hash`` column comes back as a consistent keyed hash: the same value hashes the same in every table,
  query and scope, so joins still work; NULL stays NULL; the hash is not a plain digest of the value;
- a ``hide`` column is not in the relation (``*``, ``DESCRIBE``, a direct reference all miss it);
- a token with a table allowlist reads only those tables (catalog documentation excepted);
- a token with user-level tables disabled cannot read a table with a personal-data column, nor a raw pull;
- ``EXPLAIN`` over a hashed column is refused and error text never carries the hash key.

Over the read service on the demo generation (with one column marked ``hash`` and one ``hide``): query
results, ``catalog_describe`` samples, ``catalog_list``, ``mia://caveats`` and the ``query_id`` binding all
follow the policy. The token store and ``mia mcp-token`` keep the allowlist and the switch.
"""

import hashlib
import shutil
from collections.abc import Iterator
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

import duckdb
import pytest

from mia import cli
from mia.demo.generator import write_demo
from mia.demo.identity import ADS_PROJECT_ID
from mia.mcp.reader import Caller, ReadError, ReadService
from mia.mcp.sandbox import SandboxRejected
from mia.mcp.sandbox.compiler import Relations, Scope, compile_query
from mia.mcp.sandbox.exposure import Exposure, Policy
from mia.mcp.tokens import TokenError, TokenStore
from mia.state import open_state, state_path
from mia.state.generations import PUBLISHED_DIR, GenerationStore, generation_file
from mia.state.projects import ProjectStore
from mia.state.settings import MCP_HASH_KEY, get_setting, mcp_hash_key
from mia.supervisor import QueryError, QueryResult
from mia.warehouse import catalog_dir, load_catalog, load_models, rebuild_warehouse
from mia.warehouse.graph import models_dir

KEY = "5e" * 32

SETUP = """
CREATE SCHEMA core; CREATE SCHEMA raw; CREATE SCHEMA meta;
CREATE TABLE core.revenue_events (project_id VARCHAR, user_key VARCHAR, email VARCHAR, amm_row VARCHAR,
    price DECIMAL(38,9));
INSERT INTO core.revenue_events VALUES
    ('p1', 'u-1', 'a@example.test', 'restricted-1', 9.99),
    ('p1', NULL, NULL, 'restricted-2', 4.99),
    ('p2', 'u-1', 'b@example.test', 'restricted-3', 1.99);
CREATE TABLE core.installs (project_id VARCHAR, user_key VARCHAR, country VARCHAR);
INSERT INTO core.installs VALUES ('p1', 'u-1', 'US'), ('p2', 'u-9', 'DE');
CREATE TABLE core.ad_spend (project_id VARCHAR, campaign_id VARCHAR, spend DECIMAL(38,9));
INSERT INTO core.ad_spend VALUES ('p1', 'c-1', 10), ('p2', 'c-2', 20);
CREATE TABLE raw.revenuecat__events (source VARCHAR, account_id VARCHAR, app_user_id VARCHAR);
INSERT INTO raw.revenuecat__events VALUES ('revenuecat', 'rc-1', 'u-1');
CREATE TABLE meta.columns (dataset VARCHAR, column_name VARCHAR, pii_class VARCHAR, mcp_exposure VARCHAR);
"""
CATALOG = [
    ("core.revenue_events", "project_id", "none", "show"),
    ("core.revenue_events", "user_key", "pseudonymous_id", "hash"),
    ("core.revenue_events", "email", "direct", "hash"),
    ("core.revenue_events", "amm_row", "none", "hide"),
    ("core.revenue_events", "price", "none", "show"),
    ("core.installs", "project_id", "none", "show"),
    ("core.installs", "user_key", "pseudonymous_id", "hash"),
    ("core.installs", "country", "none", "show"),
    ("core.ad_spend", "project_id", "none", "show"),
    ("core.ad_spend", "campaign_id", "none", "show"),
    ("core.ad_spend", "spend", "none", "show"),
]


def keyed(value: str, key: str = KEY) -> str:
    return hashlib.sha256((key + value).encode("utf-8")).hexdigest()


@pytest.fixture(scope="module")
def db() -> Iterator[duckdb.DuckDBPyConnection]:
    conn = duckdb.connect()
    conn.execute(SETUP)
    yield conn
    conn.close()


@pytest.fixture(scope="module")
def relations(db: duckdb.DuckDBPyConnection) -> Relations:
    rows = db.execute(
        "SELECT schema_name || '.' || table_name, column_name FROM duckdb_columns() "
        "WHERE schema_name IN ('core', 'raw', 'meta') ORDER BY schema_name, table_name, column_index"
    ).fetchall()
    tables: dict[str, list[str]] = {}
    for relation, column in rows:
        tables.setdefault(relation, []).append(column)
    return Relations.from_columns(tables, Exposure.from_catalog(CATALOG))


def run(
    db: duckdb.DuckDBPyConnection, relations: Relations, sql: str, policy: Policy | None = None,
    scope: Scope | None = None,
) -> tuple[list[str], list[tuple[Any, ...]]]:  # fmt: skip
    compiled = compile_query(sql, scope or Scope("p1"), relations, policy or Policy.of(KEY, None, True))
    cur = db.execute(compiled.sql)
    return [d[0] for d in cur.description], cur.fetchall()


# --- compiler --------------------------------------------------------------------------------------------


def test_a_hashed_column_is_a_consistent_keyed_hash(
    db: duckdb.DuckDBPyConnection, relations: Relations
) -> None:
    _, rows = run(db, relations, "SELECT user_key, email FROM core.revenue_events ORDER BY price DESC")
    assert rows == [(keyed("u-1"), keyed("a@example.test")), (None, None)]
    assert keyed("u-1") != hashlib.sha256(b"u-1").hexdigest()  # not a plain digest an agent can rebuild
    # the same value hashes the same in another table, so the agent can still join (S-10)
    _, joined = run(
        db, relations,
        "SELECT r.price, i.country FROM core.revenue_events r JOIN core.installs i USING (user_key)",
    )  # fmt: skip
    assert joined == [(Decimal("9.99"), "US")]
    # and in the portfolio scope
    _, everywhere = run(
        db,
        relations,
        "SELECT DISTINCT user_key FROM core.installs ORDER BY 1",
        scope=Scope(None, portfolio=True),
    )
    assert everywhere == sorted([(keyed("u-1"),), (keyed("u-9"),)])
    # another installation key gives other values
    _, other = run(db, relations, "SELECT user_key FROM core.installs", Policy.of("7a" * 32, None, True))
    assert other == [(keyed("u-1", "7a" * 32),)]


def test_a_hidden_column_is_not_in_the_relation(db: duckdb.DuckDBPyConnection, relations: Relations) -> None:
    columns, rows = run(db, relations, "SELECT * FROM core.revenue_events")
    assert columns == ["project_id", "user_key", "email", "price"]
    assert all("restricted" not in str(r) for r in rows)
    _, described = run(db, relations, "DESCRIBE core.revenue_events")
    assert [r[0] for r in described] == ["project_id", "user_key", "email", "price"]
    _, summary = run(db, relations, "SUMMARIZE core.revenue_events")
    assert "amm_row" not in {r[0] for r in summary}
    with pytest.raises(SandboxRejected) as refused:  # P14.21: refused as unknown before DuckDB binds it
        run(db, relations, "SELECT amm_row FROM core.revenue_events")
    assert "core.revenue_events has no column amm_row; columns: project_id, user_key, email, price" in str(
        refused.value
    )


def test_a_hidden_outer_column_is_no_correlated_name(relations: Relations) -> None:
    """P14 review r2: a hidden column of an enclosing relation is not a name a nested scope can bind to, so a
    reference to it is refused as unknown in MIA's words, like a name no relation has (no side channel)."""
    sql = "SELECT * FROM core.revenue_events r, (SELECT country FROM core.installs WHERE amm_row = 'x') i"
    with pytest.raises(SandboxRejected) as refused:
        compile_query(sql, Scope("p1"), relations, Policy.of(KEY, None, True))
    assert "core.installs has no column amm_row; columns: project_id, user_key, country" in str(refused.value)


def test_a_relation_with_every_column_hidden_is_refused(relations: Relations) -> None:
    only_hidden = Relations.from_columns(
        {"core.secret": ["blob"]}, Exposure.from_catalog([("core.secret", "blob", "none", "hide")])
    )
    with pytest.raises(SandboxRejected, match=r"every column of core\.secret is hidden"):
        compile_query(
            "SELECT 1 FROM core.secret", Scope(None, portfolio=True), only_hidden, Policy.of(KEY, None, True)
        )


def test_a_hash_needs_the_installation_key(relations: Relations) -> None:
    with pytest.raises(SandboxRejected, match="no hash key"):
        compile_query("SELECT 1 FROM core.installs", Scope("p1"), relations)
    compile_query("SELECT * FROM core.ad_spend", Scope("p1"), relations)  # nothing to hash: fine


def test_the_table_allowlist(db: duckdb.DuckDBPyConnection, relations: Relations) -> None:
    policy = Policy.of(KEY, ["core.ad_spend"], True)
    _, rows = run(db, relations, "SELECT spend FROM core.ad_spend", policy)
    assert rows == [(10,)]
    for sql in (
        "SELECT * FROM core.revenue_events",
        "SELECT a.spend FROM core.ad_spend a JOIN core.installs i USING (project_id)",
        "WITH x AS (SELECT * FROM raw.revenuecat__events) SELECT * FROM x",
        "DESCRIBE core.installs",
    ):
        with pytest.raises(SandboxRejected, match="not in this token's table allowlist"):
            run(db, relations, sql, policy)
    run(db, relations, "SELECT * FROM meta.columns", policy)  # catalog documentation stays readable


def test_the_user_level_switch(db: duckdb.DuckDBPyConnection, relations: Relations) -> None:
    policy = Policy.of(KEY, None, False)
    _, rows = run(db, relations, "SELECT campaign_id FROM core.ad_spend", policy)
    assert rows == [("c-1",)]
    for sql in (
        "SELECT price FROM core.revenue_events",  # has personal-data columns
        "SELECT country FROM core.installs",
        "SELECT account_id FROM raw.revenuecat__events",  # raw pulls are not classified per column
    ):
        with pytest.raises(SandboxRejected, match="user-level tables are disabled"):
            run(db, relations, sql, policy, scope=Scope(None, portfolio=True))
    assert relations.exposure.is_user_level("core.revenue_events")
    assert not relations.exposure.is_user_level("core.ad_spend")


def test_explain_over_a_hashed_column_is_refused(db: duckdb.DuckDBPyConnection, relations: Relations) -> None:
    with pytest.raises(SandboxRejected, match="EXPLAIN is not available"):
        run(db, relations, "EXPLAIN SELECT count(*) FROM core.installs")
    _, plan = run(db, relations, "EXPLAIN SELECT spend FROM core.ad_spend")  # no hash: allowed
    assert plan
    compiled = compile_query(
        "SELECT country FROM core.installs", Scope("p1"), relations, Policy.of(KEY, None, True)
    )
    assert compiled.hashed
    assert not compile_query(
        "SELECT 1 FROM core.ad_spend", Scope("p1"), relations, Policy.of(KEY, None, True)
    ).hashed


def test_error_text_never_carries_the_key() -> None:
    policy = Policy.of(KEY, None, True)
    context = "LINE 1: SELECT amm_row FROM (SELECT SHA256('" + KEY + "' || CAST(user_key AS TEXT)) AS ..."  # noqa: S608
    message = 'Binder Error: Referenced column "amm_row" not found\n' + context
    redacted = policy.redact(message)
    assert KEY not in redacted
    assert KEY[:16] not in redacted
    assert "LINE" not in redacted
    assert redacted.startswith('Binder Error: Referenced column "amm_row" not found')
    assert policy.digest() == Policy.of(KEY, None, True).digest()
    assert policy.digest() != Policy.of(KEY, ["core.ad_spend"], True).digest()
    assert policy.digest() != Policy.of(KEY, None, False).digest()
    assert KEY not in policy.digest()


def test_unknown_exposure_values_are_refused() -> None:
    with pytest.raises(ValueError, match="unknown mcp_exposure"):
        Exposure.from_catalog([("core.x", "y", "none", "mask")])


# --- token store, settings and CLI -----------------------------------------------------------------------


def test_tokens_keep_the_allowlist_and_the_switch(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    engine = open_state(state_path(tmp_path))
    try:
        store = TokenStore(engine)
        narrow = store.create("narrow", tables=["Core.Ad_Spend", "meta.columns"], user_level_tables=False)
        assert narrow.info.tables == ("core.ad_spend", "meta.columns")
        assert narrow.info.user_level_tables is False
        verified = store.verify(narrow.token)
        assert verified is not None
        assert (verified.tables, verified.user_level_tables) == (["core.ad_spend", "meta.columns"], False)
        wide = store.verify(store.create("wide").token)
        assert wide is not None
        assert (wide.tables, wide.user_level_tables) == (None, True)
        listed = {i.name: (i.tables, i.user_level_tables) for i in store.list()}
        assert listed == {"narrow": (("core.ad_spend", "meta.columns"), False), "wide": (None, True)}
        for bad in (["ad_spend"], ["core."], ["information_schema.tables"], ["core.x; drop"], []):
            with pytest.raises(TokenError):
                store.create("bad", tables=bad)
        # the hash key: created once, stable, 64 hex characters, never a token field
        assert get_setting(engine, MCP_HASH_KEY) is None
        key = mcp_hash_key(engine)
        assert len(key) == 64
        assert int(key, 16) >= 0
        assert mcp_hash_key(engine) == key
    finally:
        engine.dispose()
    assert cli.main([
        "mcp-token", "create", "--name", "cli", "--table", "core.ad_spend", "--no-user-level-tables",
        "--data-dir", str(tmp_path),
    ]) == 0  # fmt: skip
    out = capsys.readouterr().out
    assert "tables: core.ad_spend" in out
    assert "user-level tables: disabled" in out
    assert cli.main(["mcp-token", "list", "--data-dir", str(tmp_path)]) == 0
    listing = capsys.readouterr().out
    assert "core.ad_spend\tno-user-level" in listing


# --- the read service on the demo generation -------------------------------------------------------------

PUZZLE = ADS_PROJECT_ID
EVENTS = "core.revenue_events"
AD_TABLE = "core.ad_perf_campaign_country_daily"


class DuckWorker:
    """A worker over the generation file (the real worker is covered by the P3.07 test)."""

    def __init__(self, path: Path) -> None:
        self._path = path
        self._conn = duckdb.connect(str(path), read_only=True)

    def query(
        self,
        sql: str,
        *,
        timeout: float | None = None,
        max_rows: int = 10_000,
        interrupt_after: float | None = None,
    ) -> QueryResult:
        try:
            cur = self._conn.execute(sql)
        except duckdb.Error as exc:
            raise QueryError(type(exc).__name__, str(exc)) from exc
        rows = cur.fetchmany(max_rows + 1)
        return QueryResult(
            tuple(d[0] for d in cur.description), tuple(rows[:max_rows]), len(rows) > max_rows, self._path
        )


@pytest.fixture(scope="module")
def service(tmp_path_factory: pytest.TempPathFactory) -> Iterator[tuple[ReadService, Any]]:
    folder = tmp_path_factory.mktemp("exposure")
    engine = open_state(state_path(folder))
    store = ProjectStore(engine)
    write_demo(folder, store, end=date(2025, 10, 31), months=1)
    target = folder / "mia.duckdb"
    rebuild_warehouse(
        folder / "lake", target, load_models(models_dir()), load_catalog(catalog_dir()), store.snapshot()
    )
    with duckdb.connect(str(target)) as conn:  # a catalog that hashes user_key and hides product_id
        conn.execute(
            "UPDATE meta.columns SET mcp_exposure = 'hash' WHERE dataset = ? AND column_name = 'user_key'",
            [EVENTS],
        )
        conn.execute(
            "UPDATE meta.columns SET mcp_exposure = 'hide' WHERE dataset = ? AND column_name = 'product_id'",
            [EVENTS],
        )
    published = folder / PUBLISHED_DIR / generation_file(1)
    published.parent.mkdir(exist_ok=True)
    shutil.copyfile(target, published)
    GenerationStore(engine).record_and_switch(1, published.stat().st_size)
    worker = DuckWorker(published)
    yield ReadService(lambda: engine, lambda: worker), engine
    engine.dispose()


def caller(tables: tuple[str, ...] | None = None, user_level: bool = True) -> Caller:
    return Caller("tok_a", ("read",), None, tables, user_level)


def test_query_results_follow_the_catalog_exposure(service: tuple[ReadService, Any]) -> None:
    svc, engine = service
    key = mcp_hash_key(engine)
    page = svc.sql_query(
        caller(),
        PUZZLE,
        "SELECT * FROM core.revenue_events WHERE user_key IS NOT NULL ORDER BY occurred_at LIMIT 5",
    )
    columns = list(page.structured["columns"])  # type: ignore[call-overload]
    assert "product_id" not in columns
    keys = [r[columns.index("user_key")] for r in page.structured["rows"]]  # type: ignore[attr-defined]
    assert keys
    assert all(isinstance(k, str) and len(k) == 64 for k in keys)
    plain = svc._run(
        f"SELECT user_key FROM core.revenue_events WHERE project_id = '{PUZZLE}' "  # noqa: S608 - a test constant
        "AND user_key IS NOT NULL ORDER BY occurred_at LIMIT 5"
    )[1]
    assert keys == [keyed(str(v), key) for (v,) in plain]
    assert key not in page.text
    described = svc.catalog_describe(caller(), EVENTS, PUZZLE)
    sample = described["sample"]
    assert "product_id" not in sample["columns"]
    assert all(len(r[sample["columns"].index("user_key")] or "x" * 64) == 64 for r in sample["rows"])
    exposure = {c["name"]: c["mcp_exposure"] for c in described["columns"]}
    assert (exposure["user_key"], exposure["product_id"]) == ("hash", "hide")
    with pytest.raises(ReadError) as refused:
        svc.sql_query(caller(), PUZZLE, "SELECT product_id FROM core.revenue_events")
    assert key not in str(refused.value)
    assert "LINE" not in str(refused.value)
    with pytest.raises(ReadError, match="EXPLAIN is not available"):
        svc.sql_query(caller(), PUZZLE, "EXPLAIN SELECT user_key FROM core.revenue_events")


def test_the_catalog_and_queries_follow_the_token(service: tuple[ReadService, Any]) -> None:
    svc, _ = service
    narrow = caller(tables=(AD_TABLE,))
    listed = {t["table"] for t in svc.catalog_list(narrow)["tables"]}
    assert listed == {AD_TABLE, "meta.datasets", "meta.columns"}
    assert all(
        t["table"] in {AD_TABLE, "meta.datasets", "meta.columns"} for t in svc.caveats(narrow)["tables"]
    )
    with pytest.raises(ReadError, match="allowlist"):
        svc.sql_query(narrow, PUZZLE, "SELECT count(*) FROM core.revenue_events")
    with pytest.raises(ReadError, match="allowlist"):
        svc.catalog_describe(narrow, EVENTS, PUZZLE)
    counted = svc.sql_query(narrow, PUZZLE, "SELECT count(*) AS n FROM core.ad_perf_campaign_country_daily")
    assert counted.structured["rows"][0][0] > 0  # type: ignore[index]

    no_users = caller(user_level=False)
    listed = {t["table"] for t in svc.catalog_list(no_users)["tables"]}
    assert EVENTS not in listed
    assert AD_TABLE in listed
    assert not any(t.startswith("raw.") for t in listed)
    with pytest.raises(ReadError, match="user-level tables are disabled"):
        svc.sql_query(no_users, PUZZLE, "SELECT count(*) FROM core.revenue_events")
    with pytest.raises(ReadError, match="user-level tables are disabled"):
        svc.sql_query(no_users, "portfolio", "SELECT count(*) FROM raw.revenuecat__events")


def test_a_query_id_is_bound_to_the_policy(service: tuple[ReadService, Any]) -> None:
    svc, _ = service
    wide = caller()
    page = svc.sql_query(wide, PUZZLE, "SELECT * FROM core.ad_perf_campaign_country_daily", budget=1_000)
    query_id = str(page.structured["query_id"])
    assert query_id != "None"
    svc.sql_page(wide, PUZZLE, query_id, budget=1_000)  # same token and policy: opens
    for changed in (caller(tables=(AD_TABLE,)), caller(user_level=False)):  # same token ID, new policy
        with pytest.raises(ReadError):
            svc.sql_page(changed, PUZZLE, query_id, budget=1_000)
