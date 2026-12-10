# SPDX-License-Identifier: AGPL-3.0-only

"""Acceptance test for P3.05 (U-09, ADR-0021): the permission-aware SQL compiler.

Fixture: two projects share one Meta ad account connection (campaign bindings) and each has its own
RevenueCat project connection. The compiled queries run on DuckDB and must:

- return only the project's rows from ``core``/``link`` tables, from mixed raw pulls (row level through
  ``link.campaign_app``) and from account-level raw/meta rows of accounts bound to this project alone;
- refuse catalog-qualified names, system views, dynamic SQL, non-allowlisted functions, unknown relations,
  a CTE name used outside its scope and relations that cannot be split by project;
- give the portfolio only to a token for all projects, and then unfiltered rows;
- keep ordinary analytic queries working.
"""

from collections.abc import Iterator

import duckdb
import pytest

from mia.mcp.sandbox import SandboxRejected
from mia.mcp.sandbox.compiler import (
    ALLOWED_FUNCTIONS,
    Filter,
    LakeAccounts,
    Relations,
    Scope,
    ScopeDenied,
    compile_query,
    resolve_scope,
    rule_for,
)

SETUP = """
CREATE SCHEMA core; CREATE SCHEMA link; CREATE SCHEMA raw; CREATE SCHEMA meta;
CREATE TABLE core.projects (project_id VARCHAR, name VARCHAR);
INSERT INTO core.projects VALUES ('p1', 'Alpha app'), ('p2', 'Bravo app');
CREATE TABLE core.connections (connection_id VARCHAR, source VARCHAR, level VARCHAR, owner_project_id VARCHAR,
    display_name VARCHAR);
INSERT INTO core.connections VALUES
    ('k-meta', 'meta_ads', 'account', NULL, 'Shared BM'),
    ('k-rc1', 'revenuecat', 'project', 'p1', 'RC alpha'),
    ('k-rc2', 'revenuecat', 'project', 'p2', 'RC bravo'),
    ('k-other', 'tiktok_ads', 'account', NULL, 'Unused');
CREATE TABLE core.project_bindings (project_id VARCHAR, connection_id VARCHAR, source VARCHAR,
    selector_type VARCHAR, selector_value VARCHAR, method VARCHAR);
INSERT INTO core.project_bindings VALUES
    ('p1', 'k-meta', 'meta_ads', 'ad_account', 'act-shared', 'manual'),
    ('p2', 'k-meta', 'meta_ads', 'ad_account', 'act-shared', 'manual'),
    ('p1', 'k-meta', 'meta_ads', 'campaign', 'c-alpha', 'auto'),
    ('p2', 'k-meta', 'meta_ads', 'campaign', 'c-bravo', 'auto'),
    ('p1', 'k-rc1', 'revenuecat', 'rc_project', 'rc-alpha', 'manual'),
    ('p2', 'k-rc2', 'revenuecat', 'rc_project', 'rc-bravo', 'manual');
CREATE TABLE link.campaign_app (platform VARCHAR, campaign_id VARCHAR, app_id VARCHAR, project_id VARCHAR,
    method VARCHAR, status VARCHAR);
INSERT INTO link.campaign_app VALUES
    ('meta_ads', 'c-alpha', NULL, 'p1', 'auto', 'assigned'),
    ('meta_ads', 'c-bravo', NULL, 'p2', 'auto', 'assigned');
CREATE TABLE core.ad_perf_campaign_country_daily (platform VARCHAR, account_id VARCHAR, campaign_id VARCHAR,
    source_date DATE, country VARCHAR, spend DECIMAL(38,9), project_id VARCHAR);
INSERT INTO core.ad_perf_campaign_country_daily VALUES
    ('meta_ads', 'act-shared', 'c-alpha', DATE '2026-10-01', 'US', 10, 'p1'),
    ('meta_ads', 'act-shared', 'c-alpha', DATE '2026-10-02', 'DE', 11, 'p1'),
    ('meta_ads', 'act-shared', 'c-bravo', DATE '2026-10-01', 'US', 99, 'p2'),
    ('meta_ads', 'act-shared', 'c-loose', DATE '2026-10-01', 'US', 5, NULL);
CREATE TABLE raw.meta_ads__campaign_country_daily (source VARCHAR, account_id VARCHAR, campaign_id VARCHAR,
    source_date DATE, spend DECIMAL(38,9));
INSERT INTO raw.meta_ads__campaign_country_daily VALUES
    ('meta_ads', 'act-shared', 'c-alpha', DATE '2026-10-01', 10),
    ('meta_ads', 'act-shared', 'c-bravo', DATE '2026-10-01', 99),
    ('meta_ads', 'act-shared', 'c-loose', DATE '2026-10-01', 5);
CREATE TABLE raw.meta_ads__account_daily (source VARCHAR, account_id VARCHAR, source_date DATE,
    spend DECIMAL(38,9));
INSERT INTO raw.meta_ads__account_daily VALUES ('meta_ads', 'act-shared', DATE '2026-10-01', 114);
CREATE TABLE raw.revenuecat__events (source VARCHAR, account_id VARCHAR, event_type VARCHAR);
INSERT INTO raw.revenuecat__events VALUES
    ('revenuecat', 'rc-alpha', 'renewal'), ('revenuecat', 'rc-bravo', 'refund');
CREATE TABLE raw.loose_stream (payload VARCHAR);
INSERT INTO raw.loose_stream VALUES ('Bravo Secret Launch');
CREATE TABLE meta.datasets (dataset VARCHAR, description VARCHAR);
INSERT INTO meta.datasets VALUES ('core.projects', 'Projects.');
CREATE TABLE meta.pulls (pull_id VARCHAR, source VARCHAR, stream VARCHAR, account_id VARCHAR);
INSERT INTO meta.pulls VALUES
    ('u1', 'meta_ads', 'campaign_country_daily', 'act-shared'),
    ('u2', 'revenuecat', 'events', 'rc-alpha'),
    ('u3', 'revenuecat', 'events', 'rc-bravo');
"""

P2_MARKS = ("p2", "c-bravo", "rc-bravo", "Bravo", "k-rc2", "c-loose", "act-shared")
"""Values that must never appear in p1's results of tables whose rows belong to p2 or to no project."""


@pytest.fixture(scope="module")
def conn() -> Iterator[duckdb.DuckDBPyConnection]:
    c = duckdb.connect()
    c.execute(SETUP)
    yield c
    c.close()


@pytest.fixture(scope="module")
def relations(conn: duckdb.DuckDBPyConnection) -> Relations:
    rows = conn.execute(
        "SELECT table_schema || '.' || table_name, list(column_name ORDER BY ordinal_position) "
        "FROM information_schema.columns WHERE table_schema IN ('core', 'link', 'raw', 'meta') GROUP BY ALL"
    ).fetchall()
    return Relations.from_columns(dict(rows))


P1 = Scope("p1")
PORTFOLIO = Scope(None, portfolio=True)


def run(
    conn: duckdb.DuckDBPyConnection, relations: Relations, sql: str, scope: Scope = P1
) -> list[tuple[object, ...]]:
    return conn.execute(compile_query(sql, scope, relations).sql).fetchall()


# --- rules -----------------------------------------------------------------------------------------------


def test_rules_follow_the_columns(relations: Relations) -> None:
    expected = {
        "core.projects": Filter.PROJECT_COLUMN,
        "core.project_bindings": Filter.PROJECT_COLUMN,
        "core.connections": Filter.CONNECTIONS,
        "link.campaign_app": Filter.PROJECT_COLUMN,
        "core.ad_perf_campaign_country_daily": Filter.PROJECT_COLUMN,
        "raw.meta_ads__campaign_country_daily": Filter.CAMPAIGN,
        "raw.meta_ads__account_daily": Filter.ACCOUNT,
        "raw.revenuecat__events": Filter.ACCOUNT,
        "raw.loose_stream": Filter.PORTFOLIO_ONLY,
        "meta.datasets": Filter.GLOBAL,
        "meta.pulls": Filter.PULL,
    }
    assert {k: v.filter for k, v in relations.rules.items()} == expected
    assert rule_for("core.ad_accounts", ["platform", "account_id"]).source_column == "platform"
    with pytest.raises(ValueError, match="not a generation relation"):
        Relations.from_columns({"main.x": ["a"]})


def test_ecb_reference_rates_are_global() -> None:
    """``core.fx_rates`` (P4.02) holds public ECB rates, no project data: every project reads it as is."""
    rule = rule_for(
        "core.fx_rates", ["source_date", "source_tz", "base", "quote", "rate", "pulled_at", "pull_id"]
    )
    assert rule.filter is Filter.GLOBAL
    relations = Relations.from_columns({"core.fx_rates": ["source_date", "base", "quote", "rate"]})
    compiled = compile_query("SELECT quote, rate FROM core.fx_rates", P1, relations)
    assert "__mia_scope_project__" not in compiled.sql
    assert "project_id" not in compiled.sql
    assert compiled.relations == ("core.fx_rates",)


# --- project scope ---------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("sql", "expected"),
    [
        ("SELECT project_id, name FROM core.projects", [("p1", "Alpha app")]),
        ("SELECT connection_id FROM core.connections ORDER BY 1", [("k-meta",), ("k-rc1",)]),
        (
            "SELECT selector_value FROM core.project_bindings ORDER BY 1",
            [("act-shared",), ("c-alpha",), ("rc-alpha",)],
        ),
        ("SELECT campaign_id FROM link.campaign_app", [("c-alpha",)]),
        (
            "SELECT campaign_id, sum(spend) FROM core.ad_perf_campaign_country_daily GROUP BY ALL",
            [("c-alpha", 21)],
        ),
        ("SELECT campaign_id, spend FROM raw.meta_ads__campaign_country_daily", [("c-alpha", 10)]),
        ("SELECT count(*) FROM raw.meta_ads__account_daily", [(0,)]),
        ("SELECT account_id, event_type FROM raw.revenuecat__events", [("rc-alpha", "renewal")]),
        # P14.03 default: the pull metadata of an account the project binds shows, also when shared
        ("SELECT pull_id FROM meta.pulls ORDER BY 1", [("u1",), ("u2",)]),
        ("SELECT dataset FROM meta.datasets", [("core.projects",)]),
        ("FROM core.projects SELECT name", [("Alpha app",)]),
        # unaliased, aliased, column-aliased and fully qualified column references
        ("SELECT core.projects.name FROM core.projects", [("Alpha app",)]),
        ("SELECT p.name FROM core.projects AS p", [("Alpha app",)]),
        ("SELECT n FROM core.projects AS p(i, n)", [("Alpha app",)]),
        # joins, CTEs, subqueries and set operations are filtered at every reference
        (
            "WITH c AS (SELECT campaign_id FROM link.campaign_app) "
            "SELECT r.campaign_id FROM raw.meta_ads__campaign_country_daily r JOIN c USING (campaign_id)",
            [("c-alpha",)],
        ),
        (
            "SELECT count(*) FROM core.ad_perf_campaign_country_daily "
            "WHERE campaign_id IN (SELECT campaign_id FROM raw.meta_ads__campaign_country_daily)",
            [(2,)],
        ),
        (
            "SELECT project_id FROM core.projects UNION ALL SELECT project_id FROM link.campaign_app",
            [("p1",), ("p1",)],
        ),
        (
            "SELECT count(*) FROM core.ad_perf_campaign_country_daily "
            "WHERE project_id IS NULL OR project_id <> 'p1'",
            [(0,)],
        ),
    ],
)
def test_project_scope_returns_only_the_projects_rows(
    conn: duckdb.DuckDBPyConnection, relations: Relations, sql: str, expected: list[tuple[object, ...]]
) -> None:
    assert sorted(run(conn, relations, sql)) == sorted(expected)


def test_statistics_cover_only_the_projects_rows(
    conn: duckdb.DuckDBPyConnection, relations: Relations
) -> None:
    for sql in (
        "SUMMARIZE core.ad_perf_campaign_country_daily",
        "SUMMARIZE SELECT * FROM raw.meta_ads__campaign_country_daily",
        "DESCRIBE core.projects",
        "EXPLAIN ANALYZE SELECT * FROM raw.revenuecat__events",
    ):
        compiled = compile_query(sql, P1, relations)
        text = repr(conn.execute(compiled.sql).fetchall())
        if sql.startswith("SUMMARIZE"):
            assert not any(mark in text for mark in ("99", "c-bravo", "c-loose")), sql
    summary = run(conn, relations, "SUMMARIZE core.ad_perf_campaign_country_daily")
    spend = next(r for r in summary if r[0] == "spend")
    assert (spend[2], spend[3]) == ("10.000000000", "11.000000000")


def test_tablesample_and_pivot_apply_to_the_filtered_rows(
    conn: duckdb.DuckDBPyConnection, relations: Relations
) -> None:
    assert run(conn, relations, "SELECT name FROM core.projects TABLESAMPLE 100%") == [("Alpha app",)]
    pivot = run(
        conn,
        relations,
        "SELECT * FROM core.ad_perf_campaign_country_daily PIVOT (sum(spend) FOR country IN ('US', 'DE')) "
        "ORDER BY ALL",
    )
    assert not any(mark in repr(pivot) for mark in ("c-bravo", "c-loose"))


def test_compiled_reports_the_relations_touched(relations: Relations) -> None:
    compiled = compile_query(
        "SELECT * FROM core.projects p JOIN link.campaign_app l USING (project_id)", P1, relations
    )
    assert compiled.relations == ("core.projects", "link.campaign_app")
    assert compiled.kind == "SELECT"
    assert "project_id = 'p1'" in compiled.sql


def test_project_literal_is_quoted(conn: duckdb.DuckDBPyConnection, relations: Relations) -> None:
    sneaky = Scope("p1' OR '1' = '1")
    assert run(conn, relations, "SELECT * FROM core.projects", sneaky) == []


def test_no_leak_of_another_project_in_project_scope(
    conn: duckdb.DuckDBPyConnection, relations: Relations
) -> None:
    for relation, rule in relations.rules.items():
        if rule.filter in {Filter.PORTFOLIO_ONLY, Filter.GLOBAL}:
            continue
        rows = run(conn, relations, "SELECT * FROM " + relation)  # noqa: S608 - known names
        marks: tuple[str, ...] = (
            P2_MARKS
            if relation not in {"core.connections", "core.project_bindings", "meta.pulls"}
            else ("p2", "c-bravo", "rc-bravo", "k-rc2")
        )
        if relation in {"core.ad_perf_campaign_country_daily", "raw.meta_ads__campaign_country_daily"}:
            marks = ("p2", "c-bravo", "c-loose")
        assert not any(mark in repr(rows) for mark in marks), (relation, rows)


# --- rejections ------------------------------------------------------------------------------------------


REJECTED = {
    "catalog_qualified": "SELECT * FROM mia.core.projects",
    "information_schema": "SELECT * FROM information_schema.tables",
    "system_view_unqualified": "SELECT * FROM duckdb_tables",
    "system_function": "SELECT * FROM duckdb_tables()",
    "pg_catalog": "SELECT * FROM pg_catalog.pg_class",
    "main_schema": "SELECT * FROM main.duckdb_tables",
    "dynamic_sql": "SELECT * FROM query('SELECT * FROM core.projects')",
    "dynamic_sql_table": "SELECT * FROM query_table('core.projects')",
    "dynamic_scalar": "SELECT json_execute_serialized_sql('x')",
    "unknown_function": "SELECT core_as_of_projects(1)",
    "unknown_scalar": "SELECT pragma_version()",
    "setting": "SELECT current_setting('threads')",
    "env": "SELECT getenv('HOME')",
    "file_read": "SELECT * FROM read_parquet('/data/lake/raw/meta/x.parquet')",
    "unknown_relation": "SELECT * FROM core.nope",
    "portfolio_only_raw": "SELECT * FROM raw.loose_stream",
    "self_cte_shadow": "WITH duckdb_tables AS (SELECT * FROM duckdb_tables) SELECT * FROM duckdb_tables",
    "sibling_cte_shadow": "SELECT * FROM (WITH duckdb_tables AS (SELECT 1) SELECT 1) AS s, duckdb_tables",
    "later_cte": "WITH a AS (SELECT * FROM b), b AS (SELECT 1 AS x) SELECT * FROM a",
    "cte_in_subquery_scope": "SELECT (WITH t AS (SELECT 1) SELECT 1), * FROM t",
    "describe_system": "DESCRIBE information_schema.tables",
    "summarize_portfolio_only": "SUMMARIZE raw.loose_stream",
    "macro": "SELECT * FROM core_as_of.ad_campaigns(TIMESTAMPTZ '2026-01-01')",
}


@pytest.mark.parametrize("sql", REJECTED.values(), ids=REJECTED.keys())
def test_escapes_are_rejected(relations: Relations, sql: str) -> None:
    with pytest.raises(SandboxRejected) as caught:
        compile_query(sql, P1, relations)
    assert not any(mark in caught.value.message for mark in ("p2", "Bravo", "c-bravo"))


def test_cte_names_in_scope_are_accepted(conn: duckdb.DuckDBPyConnection, relations: Relations) -> None:
    sql = (
        "WITH a AS (SELECT 1 AS x), b AS (SELECT x FROM a) "
        "SELECT (SELECT count(*) FROM b), x FROM a UNION ALL SELECT 2, x FROM b"
    )
    assert sorted(run(conn, relations, sql)) == [(1, 1), (2, 1)]


def test_portfolio_only_relation_is_visible_in_the_portfolio(
    conn: duckdb.DuckDBPyConnection, relations: Relations
) -> None:
    assert run(conn, relations, "SELECT payload FROM raw.loose_stream", PORTFOLIO) == [
        ("Bravo Secret Launch",)
    ]


# --- portfolio and scope permission ----------------------------------------------------------------------


def test_portfolio_is_unfiltered(conn: duckdb.DuckDBPyConnection, relations: Relations) -> None:
    rows = run(conn, relations, "SELECT count(*) FROM core.ad_perf_campaign_country_daily", PORTFOLIO)
    assert rows == [(4,)]
    assert run(conn, relations, "SELECT count(*) FROM raw.meta_ads__campaign_country_daily", PORTFOLIO) == [
        (3,)
    ]


def test_resolve_scope_follows_the_token() -> None:
    assert resolve_scope(None, project="p2") == Scope("p2")
    assert resolve_scope(None, portfolio=True) == Scope(None, portfolio=True)
    assert resolve_scope(("p1",), project="p1") == Scope("p1")
    with pytest.raises(ScopeDenied, match="may not read"):
        resolve_scope(("p1",), project="p2")
    with pytest.raises(ScopeDenied, match="portfolio"):
        resolve_scope(("p1",), portfolio=True)
    with pytest.raises(ScopeDenied, match="project is required"):
        resolve_scope(None)
    with pytest.raises(ScopeDenied, match="not both"):
        resolve_scope(None, project="p1", portfolio=True)
    with pytest.raises(ValueError, match="either one project"):
        Scope(None)
    with pytest.raises(ValueError, match="either one project"):
        Scope("p1", portfolio=True)


# --- ordinary analytics keep working ---------------------------------------------------------------------


LEGIT = [
    "SELECT source_date, sum(spend) AS s, avg(spend), count(*), count(DISTINCT country) "
    "FROM core.ad_perf_campaign_country_daily GROUP BY ALL ORDER BY 1",
    "SELECT campaign_id, sum(spend) OVER (PARTITION BY campaign_id ORDER BY source_date), "
    "row_number() OVER (ORDER BY source_date), lag(spend) OVER (ORDER BY source_date) "
    "FROM core.ad_perf_campaign_country_daily",
    "SELECT date_trunc('week', source_date), strftime(source_date, '%Y-%m'), date_diff('day', source_date, "
    "DATE '2026-11-01'), extract(year FROM source_date), current_date, now() < TIMESTAMPTZ '2100-01-01' "
    "FROM core.ad_perf_campaign_country_daily",
    "SELECT coalesce(NULL, 1), nullif(1, 1), greatest(1, 2), least(1, 2), CAST('1' AS INT), "
    "TRY_CAST('x' AS INT), "
    "'1'::INT, if(true, 1, 2), CASE WHEN true THEN 1 END",
    "SELECT lower(name), upper(name), length(name), substr(name, 1, 2), concat(name, '!'), name || '?', "
    "regexp_matches(name, 'A'), regexp_replace(name, 'a', 'b'), split_part(name, ' ', 1), trim(name), "
    "replace(name, 'a', 'b'), starts_with(name, 'A'), name LIKE 'A%', name ILIKE 'a%' FROM core.projects",
    "SELECT round(2.5), floor(1.2), ceil(1.2), abs(-1), sqrt(4), power(2, 3), 2 ** 3, ln(2), log10(10), "
    "7 % 3",
    "SELECT list_transform([1, 2], x -> x + 1), list_filter([1, 2], x -> x > 1), [1, 2][1], {'a': 1}.a, "
    "struct_pack(a := 1), len([1]), array_agg(name), string_agg(name, ','), list_sort([2, 1]) "
    "FROM core.projects",
    "SELECT median(spend), quantile_cont(spend, 0.5), approx_count_distinct(country), stddev(spend), "
    "arg_max(campaign_id, spend), max_by(campaign_id, spend), count(*) FILTER (WHERE spend > 10), "
    "bool_or(spend > 10), mode(country) FROM core.ad_perf_campaign_country_daily",
    "SELECT json_extract('{\"a\": 1}', '$.a'), json_extract_string('{\"a\": 1}', '$.a'), "
    "'{\"a\": 1}'::JSON->>'a', to_json({'a': 1}), md5('x'), hash('x')",
    "SELECT * FROM generate_series(DATE '2026-10-01', DATE '2026-10-03', INTERVAL 1 DAY) t(d) "
    "LEFT JOIN core.ad_perf_campaign_country_daily a ON a.source_date = t.d",
    "SELECT unnest([1, 2]) AS n, epoch_ms(0), make_date(2026, 1, 1), strptime('2026', '%Y')",
    "EXPLAIN SELECT * FROM core.projects",
    "SELECT exists(SELECT 1 FROM core.projects), 1 IN (SELECT 1), 1 BETWEEN 0 AND 2",
]


@pytest.mark.parametrize("sql", LEGIT)
def test_ordinary_analytics_run(conn: duckdb.DuckDBPyConnection, relations: Relations, sql: str) -> None:
    run(conn, relations, sql)
    run(conn, relations, sql, PORTFOLIO)


def test_allowlist_excludes_dangerous_names() -> None:
    for name in ("query", "query_table", "read_csv", "glob", "getenv", "current_setting", "duckdb_tables"):
        assert name not in ALLOWED_FUNCTIONS


# --- store_app-bound account-level store connections (P14.02) ------------------------------------------

STORE_SETUP = """
CREATE SCHEMA core; CREATE SCHEMA link; CREATE SCHEMA raw; CREATE SCHEMA meta;
CREATE TABLE core.project_bindings (project_id VARCHAR, connection_id VARCHAR, source VARCHAR,
    selector_type VARCHAR, selector_value VARCHAR, method VARCHAR);
INSERT INTO core.project_bindings VALUES
    ('p1', 'k-play', 'google_play', 'store_app', 'pkg.a', 'manual'),
    ('p2', 'k-play', 'google_play', 'store_app', 'pkg.b', 'manual'),
    ('p1', 'k-asc', 'app_store_connect', 'store_app', '111', 'manual');
CREATE TABLE link.store_app (source VARCHAR, store_app_ref VARCHAR, account_id VARCHAR, project_id VARCHAR,
    status VARCHAR);
INSERT INTO link.store_app VALUES
    ('google_play', 'pkg.a', 'dev-1', 'p1', 'confirmed'),
    ('google_play', 'pkg.b', 'dev-1', 'p2', 'confirmed'),
    ('google_play', 'pkg.c', 'dev-1', NULL, 'unmatched'),
    ('app_store_connect', '111', 'vendor-1', 'p1', 'confirmed'),
    ('app_store_connect', '999', 'vendor-1', NULL, 'unmatched');
CREATE TABLE link.store_item_app (source VARCHAR, account_id VARCHAR, item_ref VARCHAR, store_app_ref VARCHAR,
    project_id VARCHAR);
INSERT INTO link.store_item_app VALUES
    ('google_play', 'dev-1', 'pkg.a', 'pkg.a', 'p1'),
    ('google_play', 'dev-1', 'pkg.b', 'pkg.b', 'p2'),
    ('google_play', 'dev-1', 'pkg.c', 'pkg.c', NULL),
    ('app_store_connect', 'vendor-1', '111', '111', 'p1'),
    ('app_store_connect', 'vendor-1', '555', '111', 'p1'),
    ('app_store_connect', 'vendor-1', '999', '999', NULL);
CREATE TABLE raw.google_play__stats_installs (source VARCHAR, account_id VARCHAR, package_name VARCHAR,
    fields_json VARCHAR, store_item_ref VARCHAR);
INSERT INTO raw.google_play__stats_installs VALUES
    ('google_play', 'dev-1', 'pkg.a', '{}', 'pkg.a'),
    ('google_play', 'dev-1', 'pkg.b', '{}', 'pkg.b'),
    ('google_play', 'dev-1', 'pkg.c', '{}', 'pkg.c');
CREATE TABLE raw.google_play__sales_reports (source VARCHAR, account_id VARCHAR, package_name VARCHAR,
    fields_json VARCHAR, store_item_ref VARCHAR);
INSERT INTO raw.google_play__sales_reports VALUES
    ('google_play', 'dev-1', NULL, '{"Package ID":"pkg.a"}', 'pkg.a'),
    ('google_play', 'dev-1', NULL, '{"Product ID":"pkg.b"}', 'pkg.b'),
    ('google_play', 'dev-1', NULL, '{"Package ID":"pkg.c"}', 'pkg.c'),
    ('google_play', 'dev-1', NULL, '{"Description":"fee"}', NULL);
CREATE TABLE raw.app_store_connect__subscription_event_daily (source VARCHAR, account_id VARCHAR,
    fields_json VARCHAR, store_item_ref VARCHAR);
INSERT INTO raw.app_store_connect__subscription_event_daily VALUES
    ('app_store_connect', 'vendor-1', '{"App Apple ID":"111"}', '111'),
    ('app_store_connect', 'vendor-1', '{"App Apple ID":"999"}', '999');
CREATE TABLE raw.app_store_connect__sales_summary_daily (source VARCHAR, account_id VARCHAR,
    fields_json VARCHAR, store_item_ref VARCHAR);
INSERT INTO raw.app_store_connect__sales_summary_daily VALUES
    ('app_store_connect', 'vendor-1', '{"Apple Identifier":"111"}', '111'),
    ('app_store_connect', 'vendor-1', '{"Apple Identifier":"555","Parent Identifier":"sku-111"}', '555'),
    ('app_store_connect', 'vendor-1', '{"Apple Identifier":"999"}', '999');
CREATE TABLE meta.pulls (pull_id VARCHAR, source VARCHAR, stream VARCHAR, account_id VARCHAR);
INSERT INTO meta.pulls VALUES
    ('u-play', 'google_play', 'stats_installs', 'dev-1'),
    ('u-asc', 'app_store_connect', 'sales_summary_daily', 'vendor-1');
"""
STORE_RELATIONS = (
    "raw.google_play__stats_installs",
    "raw.google_play__sales_reports",
    "raw.app_store_connect__subscription_event_daily",
    "raw.app_store_connect__sales_summary_daily",
)


@pytest.fixture(scope="module")
def store_conn() -> Iterator[duckdb.DuckDBPyConnection]:
    c = duckdb.connect()
    c.execute(STORE_SETUP)
    yield c
    c.close()


@pytest.fixture(scope="module")
def store_relations(store_conn: duckdb.DuckDBPyConnection) -> Relations:
    rows = store_conn.execute(
        "SELECT table_schema || '.' || table_name, list(column_name ORDER BY ordinal_position) "
        "FROM information_schema.columns WHERE table_schema IN ('core', 'link', 'raw', 'meta') GROUP BY ALL"
    ).fetchall()
    return Relations.from_columns(dict(rows))


def test_store_app_raw_rows_follow_store_app_bindings(
    store_conn: duckdb.DuckDBPyConnection, store_relations: Relations
) -> None:
    """P14.02 (U-09): account-level store pulls bound per app keep exactly the bound apps' rows."""
    for relation in STORE_RELATIONS:
        assert store_relations.rules[relation].filter is Filter.STORE_APP, relation

    def refs(relation: str, scope: Scope) -> list[object]:
        sql = f"SELECT store_item_ref FROM {relation}"  # noqa: S608 - known names
        return sorted((r[0] for r in run(store_conn, store_relations, sql, scope)), key=str)

    p2 = Scope("p2")
    assert refs("raw.google_play__stats_installs", P1) == ["pkg.a"]
    assert refs("raw.google_play__stats_installs", p2) == ["pkg.b"]
    assert refs("raw.google_play__sales_reports", P1) == ["pkg.a"]
    assert refs("raw.google_play__sales_reports", p2) == ["pkg.b"]
    assert refs("raw.app_store_connect__subscription_event_daily", P1) == ["111"]
    assert refs("raw.app_store_connect__sales_summary_daily", P1) == ["111", "555"]
    assert refs("raw.app_store_connect__sales_summary_daily", p2) == []
    # the portfolio keeps every row, also the lines with no app key
    assert len(refs("raw.google_play__sales_reports", PORTFOLIO)) == 4
    assert len(refs("raw.app_store_connect__sales_summary_daily", PORTFOLIO)) == 3
    # meta.pulls (P14.03): the account-wide pulls of every store account with an app of the project show,
    # also of the Play account shared with p2
    pulls = run(store_conn, store_relations, "SELECT pull_id FROM meta.pulls ORDER BY 1")
    assert pulls == [("u-asc",), ("u-play",)]
    assert run(store_conn, store_relations, "SELECT pull_id FROM meta.pulls", p2) == [("u-play",)]


# --- pull metadata and GA4 part accounts in project scope (P14.03) -------------------------------------

PULL_SETUP = """
CREATE SCHEMA core; CREATE SCHEMA link; CREATE SCHEMA raw; CREATE SCHEMA meta;
CREATE TABLE core.project_bindings (project_id VARCHAR, connection_id VARCHAR, source VARCHAR,
    selector_type VARCHAR, selector_value VARCHAR, method VARCHAR);
INSERT INTO core.project_bindings VALUES
    ('p1', 'k-play', 'google_play', 'store_app', 'pkg.a', 'manual'),
    ('p2', 'k-play', 'google_play', 'store_app', 'pkg.b', 'manual'),
    ('p3', 'k-play3', 'google_play', 'store_app', 'pkg.z', 'manual'),
    ('p1', 'k-ga4', 'ga4', 'ga4_property', 'prop-1', 'manual'),
    ('p2', 'k-ga4b', 'ga4', 'ga4_property', 'prop-2', 'manual');
CREATE TABLE link.store_app (source VARCHAR, store_app_ref VARCHAR, account_id VARCHAR, project_id VARCHAR,
    status VARCHAR);
INSERT INTO link.store_app VALUES
    ('google_play', 'pkg.a', 'dev-1', 'p1', 'confirmed'),
    ('google_play', 'pkg.b', 'dev-1', 'p2', 'confirmed'),
    ('google_play', 'pkg.c', 'dev-1', NULL, 'unmatched'),
    ('google_play', 'pkg.z', 'dev-2', 'p3', 'confirmed');
CREATE TABLE meta.pulls (pull_id VARCHAR, source VARCHAR, stream VARCHAR, account_id VARCHAR,
    source_revision VARCHAR, store_app_ref VARCHAR);
INSERT INTO meta.pulls VALUES
    ('g-a', 'google_play', 'bucket_reviews', 'dev-1', 'reviews/reviews_pkg.a_202601.csv@1', 'pkg.a'),
    ('g-b', 'google_play', 'bucket_reviews', 'dev-1', 'reviews/reviews_pkg.b_202601.csv@1', 'pkg.b'),
    ('g-c', 'google_play', 'bucket_reviews', 'dev-1', 'reviews/reviews_pkg.c_202601.csv@1', 'pkg.c'),
    ('g-sales', 'google_play', 'sales_reports', 'dev-1', 'sales/salesreport_202601.zip@1', NULL),
    ('g-z', 'google_play', 'sales_reports', 'dev-2', 'sales/salesreport_202601.zip@2', NULL),
    ('ga-1', 'ga4', 'events_daily', 'prop-1', NULL, NULL),
    ('ga-1x', 'ga4', 'agent_reports', 'prop-1:agent_x', NULL, NULL),
    ('ga-2y', 'ga4', 'agent_reports', 'prop-2:agent_y', NULL, NULL);
CREATE TABLE raw.published_pulls (source VARCHAR, stream VARCHAR, account_id VARCHAR, pull_id VARCHAR,
    data_pull_id VARCHAR, store_app_ref VARCHAR);
INSERT INTO raw.published_pulls
    SELECT source, stream, account_id, pull_id, pull_id, store_app_ref FROM meta.pulls;
CREATE TABLE meta.retention_log (retention_id VARCHAR, reason VARCHAR, source VARCHAR, stream VARCHAR,
    account_id VARCHAR);
INSERT INTO meta.retention_log VALUES
    ('r-1', 'retention', 'google_play', 'sales_reports', 'dev-1'),
    ('r-2', 'retention', 'google_play', 'sales_reports', 'dev-2'),
    ('r-3', 'erasure', NULL, NULL, NULL);
CREATE TABLE raw.ga4__agent_reports (source VARCHAR, account_id VARCHAR, property_id VARCHAR);
INSERT INTO raw.ga4__agent_reports VALUES
    ('ga4', 'prop-1:agent_x', 'prop-1'), ('ga4', 'prop-2:agent_y', 'prop-2');
"""


@pytest.fixture(scope="module")
def pull_conn() -> Iterator[duckdb.DuckDBPyConnection]:
    c = duckdb.connect()
    c.execute(PULL_SETUP)
    yield c
    c.close()


@pytest.fixture(scope="module")
def pull_relations(pull_conn: duckdb.DuckDBPyConnection) -> Relations:
    rows = pull_conn.execute(
        "SELECT table_schema || '.' || table_name, list(column_name ORDER BY ordinal_position) "
        "FROM information_schema.columns WHERE table_schema IN ('core', 'link', 'raw', 'meta') GROUP BY ALL"
    ).fetchall()
    return Relations.from_columns(dict(rows))


def _ids(
    conn: duckdb.DuckDBPyConnection,
    relations: Relations,
    sql: str,
    scope: Scope,
    lake_accounts: LakeAccounts | None = None,
) -> list[object]:
    compiled = compile_query(sql, scope, relations, lake_accounts=lake_accounts)
    return sorted(r[0] for r in conn.execute(compiled.sql).fetchall())


P1_LAKE = LakeAccounts(frozenset({("google_play", "dev-1"), ("ga4", "prop-1")}))


@pytest.mark.parametrize("lake_accounts", [P1_LAKE, None], ids=["state", "bindings"])
def test_meta_pulls_project_scope_uses_lake_accounts(
    pull_conn: duckdb.DuckDBPyConnection, pull_relations: Relations, lake_accounts: LakeAccounts | None
) -> None:
    """P14.03 (U-09): project scope shows the pulls of the project's own lake accounts (the OwnAccounts rule
    of sync_status): its apps' per-app pulls and the account-wide pulls of a shared store account, never an
    unbound or another project's app pull, nor another connection's account; GA4 part accounts
    '<property>:<report_def_id>' follow their property."""
    for relation in ("meta.pulls", "raw.published_pulls", "meta.retention_log"):
        assert pull_relations.rules[relation].filter is Filter.PULL, relation
    for relation in ("meta.pulls", "raw.published_pulls"):
        sql = f"SELECT pull_id FROM {relation}"  # noqa: S608 - known names
        assert _ids(pull_conn, pull_relations, sql, P1, lake_accounts) == ["g-a", "g-sales", "ga-1", "ga-1x"]
    assert _ids(
        pull_conn, pull_relations, "SELECT count(*) FROM meta.pulls WHERE source = 'google_play'", P1,
        lake_accounts,
    ) == [2]  # fmt: skip
    retention = "SELECT retention_id FROM meta.retention_log"
    assert _ids(pull_conn, pull_relations, retention, P1, lake_accounts) == ["r-1"]
    # the portfolio keeps every pull
    assert len(_ids(pull_conn, pull_relations, "SELECT pull_id FROM meta.pulls", PORTFOLIO)) == 8


def test_meta_pulls_other_projects_see_their_own_pulls(
    pull_conn: duckdb.DuckDBPyConnection, pull_relations: Relations
) -> None:
    """P14.03: the second project of the shared account sees its app and the account-wide pull; a project with
    its own connection (another lake account) sees only that account's pulls."""
    sql = "SELECT pull_id FROM meta.pulls"
    assert _ids(pull_conn, pull_relations, sql, Scope("p2")) == ["g-b", "g-sales", "ga-2y"]
    assert _ids(pull_conn, pull_relations, sql, Scope("p3")) == ["g-z"]
    own = LakeAccounts(frozenset({("google_play", "dev-2")}))
    assert _ids(pull_conn, pull_relations, sql, Scope("p3"), own) == ["g-z"]
    # a connection with no recorded account owns its whole connector while it is the only one (OwnAccounts)
    whole = LakeAccounts(frozenset(), frozenset({"ga4"}))
    assert _ids(pull_conn, pull_relations, sql, Scope("p3"), whole) == ["ga-1", "ga-1x", "ga-2y"]


def test_ga4_agent_reports_follow_their_property_in_project_scope(
    pull_conn: duckdb.DuckDBPyConnection, pull_relations: Relations
) -> None:
    """P14.03: raw.ga4__agent_reports rows of part account 'prop-1:agent_x' belong to the property bound to p1
    (the ACCOUNT filter compares the root of the account family)."""
    assert pull_relations.rules["raw.ga4__agent_reports"].filter is Filter.ACCOUNT
    sql = "SELECT account_id FROM raw.ga4__agent_reports"
    assert _ids(pull_conn, pull_relations, sql, P1) == ["prop-1:agent_x"]
    assert _ids(pull_conn, pull_relations, sql, Scope("p2")) == ["prop-2:agent_y"]
    assert _ids(pull_conn, pull_relations, sql, Scope("p3")) == []


# --- P14.07: the catalog never advertises a relation an agent cannot query ---------------------------------

GA4_REPORT_DEFS_COLUMNS = (
    "report_def_id", "title", "origin", "stream", "dimensions", "metrics", "cohort", "definition_json",
)  # fmt: skip


def test_ga4_report_defs_is_readable_in_project_scope() -> None:
    assert rule_for("meta.ga4_report_defs", GA4_REPORT_DEFS_COLUMNS).filter is Filter.GLOBAL
    relations = Relations.from_columns({"meta.ga4_report_defs": GA4_REPORT_DEFS_COLUMNS})
    compiled = compile_query("SELECT report_def_id FROM meta.ga4_report_defs", P1, relations)
    assert compiled.relations == ("meta.ga4_report_defs",)
    assert "WHERE" not in compiled.sql.upper()


def test_ga4_report_defs_holds_only_shipped_defaults() -> None:
    """The global rule holds only while the table carries no agent (per-project) definitions."""
    from mia.warehouse.reportdefs import publish_report_defs

    with duckdb.connect() as c:
        publish_report_defs(c)
        origins = c.execute("SELECT DISTINCT origin FROM meta.ga4_report_defs").fetchall()
        columns = [r[0] for r in c.execute("DESCRIBE meta.ga4_report_defs").fetchall()]
    assert origins == [("default",)]
    assert "project_id" not in columns


def test_unknown_relation_refusal_points_to_the_catalog(relations: Relations) -> None:
    tables = {**relations.columns, "core.store_reviews": ("project_id", "review_id")}
    known = Relations.from_columns(tables)
    with pytest.raises(SandboxRejected) as system:
        compile_query("select * from information_schema.columns", P1, known)
    assert "meta.columns" in str(system.value)
    assert "catalog_list" in str(system.value)
    with pytest.raises(SandboxRejected) as typo:
        compile_query("select * from core.store_review", P1, known)
    assert "does not exist" in str(typo.value)
    assert "closest: core.store_reviews" in str(typo.value)
    with pytest.raises(SandboxRejected) as gaps:
        compile_query("select * from meta.gaps", P1, known)
    assert "meta.gaps does not exist" in str(gaps.value)
    assert "catalog_list" in str(gaps.value)


def test_unknown_relation_hints_only_at_relations_the_token_may_read(relations: Relations) -> None:
    from mia.mcp.sandbox.exposure import Policy

    tables = {**relations.columns, "core.store_reviews": ("project_id", "review_id")}
    known = Relations.from_columns(tables)
    policy = Policy("k", frozenset({"core.projects", "core.store_review"}))
    with pytest.raises(SandboxRejected) as refused:
        compile_query("select * from core.store_review", P1, known, policy)
    assert "core.store_reviews" not in str(refused.value)


def test_documented_but_unbuilt_relation_names_its_reason(relations: Relations) -> None:
    reason = "waiting for the first pull of ecb_fx/daily_rates"
    unbuilt = Relations.from_columns(
        relations.columns, unbuilt={"core.fx_rates": reason, "core.projects": "ignored: it is built"},
        generation=7,
    )  # fmt: skip
    assert "core.projects" not in unbuilt.unbuilt
    with pytest.raises(SandboxRejected) as refused:
        compile_query("SELECT * FROM core.fx_rates", P1, unbuilt)
    assert str(refused.value).endswith(
        f"core.fx_rates is documented but not built in generation 7: {reason}; see sync_status"
    )


# --- P14.21: a wrong column name is refused with the table's columns ----------------------------------------

CAMPAIGN_COLUMNS = ("project_id", "platform", "account_id", "campaign_id", "name", "status")


def test_unknown_column_is_refused_with_the_table_columns(
    conn: duckdb.DuckDBPyConnection, relations: Relations
) -> None:
    """A wrong column name is refused in MIA's words (the table, its columns, the closest names and
    catalog_describe), never a DuckDB binder error about the compiler's rewrite; a select alias in ORDER BY,
    a CTE's columns, a lambda parameter, a struct field and a correlated outer column still compile."""
    known = Relations.from_columns({**relations.columns, "core.ad_campaigns": CAMPAIGN_COLUMNS})
    for sql in (
        "select c.campaign_name from core.ad_campaigns c",
        "select campaign_name from core.ad_campaigns",
        "select core.ad_campaigns.campaign_name from core.ad_campaigns",
        "select count(*) from core.ad_campaigns c where c.campaign_name = 'x'",
    ):
        with pytest.raises(SandboxRejected) as refused:
            compile_query(sql, P1, known)
        message = str(refused.value)
        assert "core.ad_campaigns has no column campaign_name" in message, sql
        assert "columns: project_id, platform, account_id, campaign_id, name, status" in message, sql
        assert "closest: " in message, sql
        assert "catalog_describe core.ad_campaigns" in message, sql
        assert "Values list" not in message, sql

    for sql in (
        "select spend * 2 as doubled from core.ad_perf_campaign_country_daily order by doubled",
        "with t as (select campaign_id as cid, sum(spend) as total from core.ad_perf_campaign_country_daily "
        "group by 1) select cid, total from t order by total",
        "select x.cid from (select campaign_id as cid from core.ad_perf_campaign_country_daily) x",
        "select list_transform([1, 2], v -> v + 1) from core.projects",
        "select p.name from core.projects p where exists (select 1 "
        "from core.ad_perf_campaign_country_daily a where a.project_id = p.project_id and name is not null)",
        "select name, count(*) as n from core.projects group by name having n > 0 order by n",
    ):
        compile_query(sql, P1, known)
    for sql in (
        "select spend * 2 as doubled from core.ad_perf_campaign_country_daily order by doubled",
        "with t as (select campaign_id as cid, sum(spend) as total from core.ad_perf_campaign_country_daily "
        "group by 1) select cid, total from t order by total",
        "select p.name from core.projects p where exists (select 1 "
        "from core.ad_perf_campaign_country_daily a where a.project_id = p.project_id and name is not null)",
    ):
        run(conn, known, sql)


def test_binder_error_names_the_relation_not_the_rewrite(
    conn: duckdb.DuckDBPyConnection, relations: Relations
) -> None:
    """A binder error the column check leaves to DuckDB (an outer column of a correlated subquery) is named
    by its logical relation, not by the alias of the compiler's filtered subquery (P14.21)."""
    compiled = compile_query(
        "select 1 from core.projects p where exists (select 1 from core.ad_perf_campaign_country_daily a "
        "where p.nope = 1)",
        P1,
        relations,
    )
    with pytest.raises(duckdb.BinderException) as failed:
        conn.execute(compiled.sql)
    assert 'Values list "p"' in str(failed.value)
    message = compiled.binder_message(str(failed.value))
    assert "core.projects (as p)" in message
    assert "Values list" not in message


RAW_SETUP = """
CREATE TABLE raw.play__current (source VARCHAR, account_id VARCHAR, "Country" VARCHAR, fields_json JSON);
INSERT INTO raw.play__current VALUES ('google_play', 'act-shared', 'US', '{"Daily User Installs": "3"}');
"""
"""A raw __current view with a capitalised column and fields_json keys (P14.19)."""


@pytest.mark.parametrize(
    "sql",
    [
        # case and quoted identifiers: DuckDB matches names case-insensitively
        "select COUNTRY, Spend from core.ad_perf_campaign_country_daily",
        'select "Country", "SPEND" from core.ad_perf_campaign_country_daily',
        'select "Country", country from raw.play__current',
        # USING and NATURAL joins: the joined column belongs to both relations
        "select campaign_id, sum(a.spend) from core.ad_perf_campaign_country_daily a "
        "join link.campaign_app l using (platform, campaign_id) group by campaign_id",
        "select a.campaign_id, status from core.ad_perf_campaign_country_daily a "
        "natural join link.campaign_app l",
        # fields_json keys of a raw __current view
        "select fields_json->>'Daily User Installs' as installs from raw.play__current",
        "select r.fields_json->>'$.\"Daily User Installs\"' from raw.play__current r",
        "select json_extract_string(fields_json, '$.\"Daily User Installs\"') from raw.play__current",
        # star modifiers and ALL
        "select * exclude (spend) from core.ad_perf_campaign_country_daily",
        "select a.* exclude (spend) from core.ad_perf_campaign_country_daily a",
        "select * replace (spend * 2 as spend) from core.ad_perf_campaign_country_daily",
        "select country, sum(spend) from core.ad_perf_campaign_country_daily group by all order by all",
        # PIVOT and UNPIVOT as a relation
        "select * from core.ad_perf_campaign_country_daily pivot (sum(spend) for country in ('US', 'DE'))",
        "select * from (pivot core.ad_perf_campaign_country_daily on country using sum(spend) "
        "group by campaign_id)",
        "select k, v from (unpivot (select campaign_id, spend from core.ad_perf_campaign_country_daily) "
        "on spend into name k value v)",
        # window functions, QUALIFY and select aliases
        "select campaign_id, row_number() over (partition by campaign_id order by spend desc) as rn "
        "from core.ad_perf_campaign_country_daily qualify rn = 1",
        "select campaign_id from core.ad_perf_campaign_country_daily "
        "qualify row_number() over (partition by campaign_id order by spend) = 1",
        "select sum(spend) over w from core.ad_perf_campaign_country_daily "
        "window w as (partition by country)",
        "select spend * 2 as d, d + 1 as e from core.ad_perf_campaign_country_daily",
        'select spend as "My Total" from core.ad_perf_campaign_country_daily order by "My Total"',
        # an unqualified outer column in a LATERAL subquery
        "select a.campaign_id, x.n from core.ad_perf_campaign_country_daily a, lateral (select count(*) as n "
        "from link.campaign_app where status = 'assigned' and campaign_id = a.campaign_id and spend > 0) x",
        # P14 review r1: an unqualified outer column in a nested scope (UNION branch inside EXISTS or IN,
        # a CTE or derived table inside a scalar subquery, an implicit LATERAL derived table)
        "select spend from core.ad_perf_campaign_country_daily where exists (select 1 from link.campaign_app "
        "where status = 'assigned' and spend > 0 union all select 1 from link.campaign_app where spend < 0)",
        "select spend from core.ad_perf_campaign_country_daily where campaign_id in (select campaign_id "
        "from link.campaign_app where spend > 0 union select campaign_id from link.campaign_app)",
        "select (with x as (select status from link.campaign_app where spend > 0) select max(status) from x) "
        "from core.ad_perf_campaign_country_daily",
        "select (select max(s) from (select status as s from link.campaign_app where spend > 0)) "
        "from core.ad_perf_campaign_country_daily",
        "select * from core.ad_perf_campaign_country_daily t, (select status || spend as v "
        "from link.campaign_app l where l.campaign_id = t.campaign_id) x",
        # P14 review r2: a SELECT * derived table offers its source's columns to a sibling's outer reference
        "select * from (select * from core.ad_perf_campaign_country_daily) a, (select status || spend as v "
        "from link.campaign_app) x",
    ],
)
def test_valid_queries_pass_the_column_check(sql: str) -> None:
    """P14.21 check: the unknown-column refusal has no false positive; each query compiles and runs."""
    with duckdb.connect() as c:
        c.execute(SETUP)
        c.execute(RAW_SETUP)
        rows = c.execute(
            "SELECT table_schema || '.' || table_name, list(column_name ORDER BY ordinal_position) "
            "FROM information_schema.columns WHERE table_schema IN ('core', 'link', 'raw', 'meta') "
            "GROUP BY ALL"
        ).fetchall()
        known = Relations.from_columns(dict(rows))
        c.execute(compile_query(sql, P1, known).sql).fetchall()


# --- P15.17: an unknown column name points to the documented column of the same meaning --------------------

ALIASED_TABLES = {
    "core.revenue_events": (
        "provider", "account_id", "event_id", "event_type", "raw_event_type", "occurred_at", "source_date",
        "source_tz", "user_key", "product_id", "price", "currency", "pulled_at", "pull_id",
    ),
    "core.fx_rates": ("source_date", "source_tz", "base", "quote", "rate", "pulled_at", "pull_id"),
    "raw.revenuecat__customers": (
        "customer_id", "first_seen_at", "last_seen_at", "details_read", "source", "stream", "account_id",
        "pulled_at", "pull_id",
    ),
}  # fmt: skip
CATALOG_ALIASES = {
    "core.revenue_events": {"event_at": "occurred_at"},
    "core.fx_rates": {"rate_date": "source_date"},
    "raw.revenuecat__customers": {"user_key": "customer_id"},
}


@pytest.mark.parametrize(
    ("sql", "column"),
    [
        ("select max(event_at) from core.revenue_events", "occurred_at"),
        ("select max(rate_date) from core.fx_rates", "source_date"),
        ("select user_key from raw.revenuecat__customers", "customer_id"),
        ("select r.EVENT_AT from core.revenue_events r", "occurred_at"),
    ],
)
def test_unknown_column_names_the_aliased_column_first(sql: str, column: str) -> None:
    """A column name the catalog declares as an alias of another column (MIA names the same concept
    differently in another table) is refused with that column first and `did you mean <column>`, before
    the spelling neighbours (P15.17)."""
    aliased = Relations.from_columns(ALIASED_TABLES, aliases=CATALOG_ALIASES)
    for scope in (P1, PORTFOLIO):
        with pytest.raises(SandboxRejected) as refused:
            compile_query(sql, scope, aliased)
        message = str(refused.value)
        assert f"did you mean {column}" in message, message
        assert message.split("closest: ", 1)[1].split(",")[0].split(";")[0] == column, message


def test_an_alias_of_a_hidden_column_is_never_named() -> None:
    """An alias of a ``hide`` column is not served (S-10): the refusal does not name the hidden column."""
    from mia.mcp.sandbox.exposure import Exposure

    exposure = Exposure.from_catalog([("raw.revenuecat__customers", "customer_id", "direct", "hide")])
    aliased = Relations.from_columns(ALIASED_TABLES, exposure, aliases=CATALOG_ALIASES)
    with pytest.raises(SandboxRejected) as refused:
        compile_query("select user_key from raw.revenuecat__customers", PORTFOLIO, aliased)
    assert "customer_id" not in str(refused.value)


def test_an_alias_without_its_column_is_left_out() -> None:
    """An alias whose column the relation does not have (or that is itself a column) is never served."""
    aliased = Relations.from_columns(
        ALIASED_TABLES,
        aliases={
            "core.fx_rates": {"rate_date": "no_such_column", "rate": "source_date"},
            "core.nope": {"a": "b"},
        },
    )
    assert aliased.aliases == {}


@pytest.mark.parametrize(
    "sql",
    [
        "select spend from core.ad_perf_campaign_country_daily where exists (select 1 from link.campaign_app "
        "where nope > 0 union all select 1 from link.campaign_app)",
        "select (with x as (select status from link.campaign_app where nope > 0) select max(status) from x) "
        "from core.ad_perf_campaign_country_daily",
        "with x as (select nope from link.campaign_app) select * from x",
        "select * from (select nope from link.campaign_app) x",
        "with x as (select spend from link.campaign_app) "
        "select * from core.ad_perf_campaign_country_daily, x",
        # P14 review r2: a SELECT * sibling derived table no longer disables the check
        "select * from (select * from core.ad_perf_campaign_country_daily) a, "
        "(select nope from link.campaign_app) b",
        "select * from (select a.* from core.ad_perf_campaign_country_daily a) a, "
        "(select nope from link.campaign_app) b",
    ],
)
def test_an_unknown_column_in_a_nested_scope_is_still_refused(sql: str, relations: Relations) -> None:
    """P14 review r1: an outer scope is consulted only for names it has; a name no visible relation has is
    still refused (a top-level CTE cannot see the main query's FROM)."""
    with pytest.raises(SandboxRejected, match=r"link\.campaign_app has no column"):
        compile_query(sql, P1, relations)


def test_an_ambiguous_unqualified_column_is_left_to_duckdb(
    conn: duckdb.DuckDBPyConnection, relations: Relations
) -> None:
    """A column two joined relations both have is not refused by the column check; DuckDB names the
    ambiguity (P14.21 check)."""
    compiled = compile_query(
        "select project_id from core.ad_perf_campaign_country_daily a "
        "join link.campaign_app l on a.campaign_id = l.campaign_id",
        P1,
        relations,
    )
    with pytest.raises(duckdb.BinderException, match="Ambiguous reference to column name"):
        conn.execute(compiled.sql)
