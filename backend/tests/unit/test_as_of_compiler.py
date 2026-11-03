# SPDX-License-Identifier: AGPL-3.0-only

"""Acceptance test for P7.06 (ADR-0026, V-02): ``sql_query(as_of=...)`` through the sandbox compiler.

- ``publish_as_of_macros`` creates ``core_as_of.<table>(ts)`` for every ``core`` table with an
  interval-carrying ``hist.<table>_versions``, with the ``core`` table's columns in order; a versions table
  missing a ``core`` column fails the build;
- with ``as_of`` the compiler reads every ``core`` table from its macro inside the same project filter and
  exposure projection, in project and portfolio scope, in CTEs, joins and ``DESCRIBE``; ``hist``/``link``
  relations are read as they are; a ``core`` table without versions is refused; the agent cannot name the
  macros;
- the instant is parsed (ISO date or date-time, UTC without an offset) and written from the parsed value.
"""

from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta, timezone

import duckdb
import pytest

from mia.mcp.sandbox import SandboxRejected
from mia.mcp.sandbox.compiler import Relations, Scope, compile_query, parse_as_of
from mia.mcp.sandbox.exposure import Exposure, Policy
from mia.warehouse.asof import AsOfModelError, as_of_tables, publish_as_of_macros

T1 = datetime(2026, 1, 8, 6, tzinfo=UTC)
T2 = T1 + timedelta(days=1)
T3 = T1 + timedelta(days=2)

SETUP = f"""
CREATE SCHEMA core; CREATE SCHEMA hist; CREATE SCHEMA link;
CREATE TABLE core.ad_perf_campaign_country_daily (platform VARCHAR, campaign_id VARCHAR, source_date DATE,
    country VARCHAR, spend DECIMAL(38,9), project_id VARCHAR, pulled_at TIMESTAMPTZ);
CREATE TABLE hist.ad_perf_campaign_country_daily_versions (platform VARCHAR, campaign_id VARCHAR,
    source_date DATE, country VARCHAR, spend DECIMAL(38,9), project_id VARCHAR, pulled_at TIMESTAMPTZ,
    pull_id VARCHAR, valid_from TIMESTAMPTZ, valid_to TIMESTAMPTZ, retracted_at TIMESTAMPTZ);
-- p1: 10 at T1, restated to 12 at T2 (DE disappears), a stale copy of T1 pulled at T3 never wins
INSERT INTO hist.ad_perf_campaign_country_daily_versions VALUES
    ('meta_ads', 'c-alpha', DATE '2026-01-05', 'US', 10, 'p1', '{T1}', 'a1', '{T1}', '{T2}', NULL),
    ('meta_ads', 'c-alpha', DATE '2026-01-05', 'DE', 5, 'p1', '{T1}', 'a1', '{T1}', '{T2}', '{T2}'),
    ('meta_ads', 'c-alpha', DATE '2026-01-05', 'US', 12, 'p1', '{T2}', 'a2', '{T2}', 'infinity', NULL),
    ('meta_ads', 'c-alpha', DATE '2026-01-05', 'US', 10, 'p1', '{T3}', 'a3', NULL, NULL, NULL),
    ('meta_ads', 'c-bravo', DATE '2026-01-05', 'US', 99, 'p2', '{T1}', 'b1', '{T1}', 'infinity', NULL);
INSERT INTO core.ad_perf_campaign_country_daily
    SELECT platform, campaign_id, source_date, country, spend, project_id, pulled_at
    FROM hist.ad_perf_campaign_country_daily_versions WHERE valid_to = 'infinity';
CREATE TABLE core.apps (app_id VARCHAR, project_id VARCHAR, name VARCHAR);
INSERT INTO core.apps VALUES ('a-1', 'p1', 'Alpha'), ('a-2', 'p2', 'Bravo');
CREATE TABLE link.campaign_app (platform VARCHAR, campaign_id VARCHAR, project_id VARCHAR, status VARCHAR);
INSERT INTO link.campaign_app VALUES ('meta_ads', 'c-alpha', 'p1', 'assigned'), ('meta_ads', 'c-bravo', 'p2',
    'assigned');
"""  # noqa: S608 - fixed fixture text
TABLE = "core.ad_perf_campaign_country_daily"
P1, PORTFOLIO = Scope("p1"), Scope(None, portfolio=True)
SPEND = f"SELECT campaign_id, country, spend FROM {TABLE} ORDER BY ALL"  # noqa: S608 - fixed name


def _columns(conn: duckdb.DuckDBPyConnection) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for schema, table, column in conn.execute(
        "SELECT schema_name, table_name, column_name FROM duckdb_columns()"
        " WHERE schema_name IN ('core', 'hist', 'link') ORDER BY schema_name, table_name, column_index"
    ).fetchall():
        out.setdefault(f"{schema}.{table}", []).append(column)
    return out


@pytest.fixture
def conn() -> Iterator[duckdb.DuckDBPyConnection]:
    c = duckdb.connect(":memory:")
    c.execute(SETUP)
    assert publish_as_of_macros(c) == ("ad_perf_campaign_country_daily",)
    yield c
    c.close()


@pytest.fixture
def relations(conn: duckdb.DuckDBPyConnection) -> Relations:
    return Relations.from_columns(_columns(conn), as_of=["ad_perf_campaign_country_daily"])


def run(conn: duckdb.DuckDBPyConnection, sql: str) -> list[tuple[object, ...]]:
    return conn.execute(sql).fetchall()


def test_macro_has_the_core_columns_and_equals_core_at_the_newest_pull(
    conn: duckdb.DuckDBPyConnection,
) -> None:
    newest = run(conn, f"SELECT * FROM core_as_of.ad_perf_campaign_country_daily(TIMESTAMPTZ '{T3}')")  # noqa: S608
    described = run(conn, "DESCRIBE SELECT * FROM core_as_of.ad_perf_campaign_country_daily(now())")
    assert [r[0] for r in described] == _columns(conn)[TABLE]
    assert sorted(newest) == sorted(run(conn, f"SELECT * FROM {TABLE}"))  # noqa: S608 - fixed name


def test_versions_missing_a_core_column_fail_the_build() -> None:
    columns = {
        "core.x": ["a", "b"],
        "hist.x_versions": ["a", "valid_from", "valid_to"],
    }
    with pytest.raises(AsOfModelError, match="b"):
        as_of_tables(columns)
    # versions without an interval (or no versions) get no macro
    assert as_of_tables({"core.x": ["a"], "hist.x_versions": ["a"], "core.y": ["a"]}) == {}


@pytest.mark.parametrize(
    ("instant", "expected"),
    [
        (T1 - timedelta(microseconds=1), []),
        (T1, [("c-alpha", "DE", 5), ("c-alpha", "US", 10)]),
        (T2 - timedelta(microseconds=1), [("c-alpha", "DE", 5), ("c-alpha", "US", 10)]),
        (T2, [("c-alpha", "US", 12)]),
        (T3, [("c-alpha", "US", 12)]),  # the stale download never wins
        (datetime(2030, 1, 1, tzinfo=UTC), [("c-alpha", "US", 12)]),
    ],
)
def test_as_of_reads_core_at_the_instant_in_project_scope(
    conn: duckdb.DuckDBPyConnection,
    relations: Relations,
    instant: datetime,
    expected: list[tuple[object, ...]],
) -> None:
    compiled = compile_query(SPEND, P1, relations, as_of=instant)
    assert compiled.as_of == instant
    assert "core_as_of" in compiled.sql
    assert [(c, k, int(s)) for c, k, s in run(conn, compiled.sql)] == expected  # type: ignore[call-overload]


def test_portfolio_ctes_joins_and_describe(conn: duckdb.DuckDBPyConnection, relations: Relations) -> None:
    portfolio = compile_query(SPEND, PORTFOLIO, relations, as_of=T1)
    assert [(c, k, int(s)) for c, k, s in run(conn, portfolio.sql)] == [  # type: ignore[call-overload]
        ("c-alpha", "DE", 5),
        ("c-alpha", "US", 10),
        ("c-bravo", "US", 99),
    ]
    sql = (
        "WITH d AS (SELECT p.campaign_id, sum(p.spend) AS spend "
        "FROM core.ad_perf_campaign_country_daily AS p "
        "JOIN link.campaign_app AS l ON l.campaign_id = p.campaign_id GROUP BY ALL) "
        "SELECT core.ad_perf_campaign_country_daily.country, d.spend "
        "FROM core.ad_perf_campaign_country_daily JOIN d USING (campaign_id) ORDER BY ALL"
    )
    assert [(k, int(s)) for k, s in run(conn, compile_query(sql, P1, relations, as_of=T1).sql)] == [  # type: ignore[call-overload]
        ("DE", 15),
        ("US", 15),
    ]
    described = compile_query(f"DESCRIBE {TABLE}", P1, relations, as_of=T1)
    assert described.sql.startswith("DESCRIBE")
    assert [r[0] for r in run(conn, described.sql)] == _columns(conn)[TABLE]


def test_hist_and_link_are_read_as_they_are(conn: duckdb.DuckDBPyConnection, relations: Relations) -> None:
    sql = "SELECT count(*) FROM hist.ad_perf_campaign_country_daily_versions"
    assert run(conn, compile_query(sql, P1, relations, as_of=T1).sql) == [(4,)]
    assert "core_as_of" not in compile_query(sql, P1, relations, as_of=T1).sql


def test_exposure_projection_applies_to_the_macro(
    conn: duckdb.DuckDBPyConnection, relations: Relations
) -> None:
    exposure = Exposure.from_catalog([(TABLE, "country", "none", "hide")])
    hidden = Relations(relations.rules, relations.columns, exposure, relations.as_of)
    compiled = compile_query(f"SELECT * FROM {TABLE}", P1, hidden, Policy(), as_of=T2)  # noqa: S608
    names = [d[0] for d in conn.execute(compiled.sql).description]
    assert "country" not in names
    assert "spend" in names


def test_refusals(relations: Relations) -> None:
    with pytest.raises(SandboxRejected, match="no version history"):
        compile_query("SELECT * FROM core.apps", P1, relations, as_of=T1)
    # without as_of the same table is fine
    compile_query("SELECT * FROM core.apps", P1, relations)
    with pytest.raises(SandboxRejected):
        compile_query(
            f"SELECT * FROM core_as_of.ad_perf_campaign_country_daily(TIMESTAMPTZ '{T1}')",  # noqa: S608
            P1,
            relations,
            as_of=T1,
        )
    with pytest.raises(ValueError, match="as_of macro"):
        Relations.from_columns({"core.x": ["a"]}, as_of=["y"])


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("2026-01-08", datetime(2026, 1, 8, tzinfo=UTC)),
        ("2026-01-08T06:00Z", T1),
        ("2026-01-08T06:00:00", T1),
        ("2026-01-08T09:00:00+03:00", T1),
        (datetime(2026, 1, 8, 9, tzinfo=timezone(timedelta(hours=3))), T1),
        (date(2026, 1, 8), datetime(2026, 1, 8, tzinfo=UTC)),
    ],
)
def test_parse_as_of(value: object, expected: datetime) -> None:
    got = parse_as_of(value)
    assert got == expected
    assert got.tzinfo == UTC


@pytest.mark.parametrize(
    "value", ["", "yesterday", "2026-01-08'; DROP TABLE x; --", "2026-13-01", 12, None, "9" * 100]
)
def test_parse_as_of_refuses_anything_else(value: object) -> None:
    with pytest.raises(SandboxRejected, match="as_of"):
        parse_as_of(value)


@pytest.mark.parametrize(
    "value",
    [
        "9999-12-31T23:59:59-05:00",
        "0001-01-01T00:00:00+05:00",
        datetime(9999, 12, 31, 23, tzinfo=timezone(timedelta(hours=-5))),
        datetime(1, 1, 1, tzinfo=timezone(timedelta(hours=5))),
    ],
)
def test_parse_as_of_rejects_out_of_range_instants_cleanly(value: object, relations: Relations) -> None:
    with pytest.raises(SandboxRejected, match="as_of must be an ISO 8601"):
        parse_as_of(value)
    with pytest.raises(SandboxRejected, match="as_of must be an ISO 8601"):
        compile_query(SPEND, P1, relations, as_of=value)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("value", "literal"),
    [
        ("0001-01-01T00:00:00Z", "0001-01-01 00:00:00.000000+00"),
        ("0999-06-01T05:00:00+05:00", "0999-06-01 00:00:00.000000+00"),
        ("9999-12-31T23:59:59Z", "9999-12-31 23:59:59.000000+00"),
    ],
)
def test_extreme_in_range_instants_compile_to_a_valid_literal(
    conn: duckdb.DuckDBPyConnection, relations: Relations, value: str, literal: str
) -> None:
    compiled = compile_query(SPEND, P1, relations, as_of=parse_as_of(value))
    assert literal in compiled.sql
    expected = [] if literal < "2026" else [("c-alpha", "US", 12)]
    assert [(c, k, int(s)) for c, k, s in run(conn, compiled.sql)] == expected  # type: ignore[call-overload]


def test_literal_comes_from_the_parsed_value(relations: Relations) -> None:
    compiled = compile_query(SPEND, P1, relations, as_of=parse_as_of("2026-01-08T09:00:00.5+03:00"))
    assert "2026-01-08 06:00:00.500000+00" in compiled.sql


def test_runner_precheck_lets_through_only_the_compiled_macro_call(relations: Relations) -> None:
    from mia.mcp.sandbox.precheck import precheck

    compiled = compile_query(SPEND, P1, relations, as_of=T1)
    with pytest.raises(SandboxRejected):
        precheck(compiled.sql)  # agent-side check: the macro schema is never allowed
    assert precheck(compiled.sql, as_of_macros=True).sql == compiled.sql
    for other in (
        "SELECT * FROM core_as_of.x(now())",
        "SELECT * FROM core_as_of.x(CAST('2026-01-01' AS TIMESTAMPTZ), 1)",
        "SELECT * FROM core_as_of.x(CAST('2026-01-01' AS DATE))",
        "SELECT * FROM mia.core_as_of.x(CAST('2026-01-01' AS TIMESTAMPTZ))",
        "SELECT * FROM core.x(CAST('2026-01-01' AS TIMESTAMPTZ))",
        "SELECT * FROM core_as_of.read_csv(CAST('/etc/passwd' AS TIMESTAMPTZ))",
    ):
        with pytest.raises(SandboxRejected):
            precheck(other, as_of_macros=True)
