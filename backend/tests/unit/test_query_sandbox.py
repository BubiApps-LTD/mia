# SPDX-License-Identifier: AGPL-3.0-only

"""Acceptance test for P3.04 (S-02, T-01): the query sandbox in front of the query worker.

- ``precheck`` lets through exactly one ``SELECT``/``WITH``/``DESCRIBE``/``SUMMARIZE``/``EXPLAIN``
  statement and refuses every other statement, file/system/dynamic-SQL function, recursive CTE, unbounded
  generator and relation outside the generation's schemas (the 58-query corpus is ``sandbox:test``);
- the worker runs the regenerated text, which DuckDB accepts for ordinary analytic queries;
- the timeout is 30 s by default and at most 120 s; a query past it is interrupted in the worker, which
  keeps serving without a restart.
"""

import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import duckdb
import pytest

from mia.mcp.sandbox import (
    ALLOWED_STATEMENTS,
    DEFAULT_TIMEOUT_S,
    FORBIDDEN_STATEMENTS,
    MAX_TIMEOUT_S,
    QuerySandbox,
    SandboxRejected,
    SandboxTimeout,
    precheck,
    resolve_timeout,
)
from mia.supervisor import QueryResult, QueryWorkerSupervisor
from mia.warehouse.worker import WorkerLimits

LEGIT = [
    "SELECT 1",
    "select 1;",
    "WITH t AS (SELECT 1 AS a) SELECT a FROM t",
    "FROM core.events",
    "SELECT kind, count(*) AS n, sum(amount) FROM core.events GROUP BY ALL ORDER BY kind",
    "SELECT e.id, k.label FROM core.events e JOIN core.kinds k ON e.kind = k.kind WHERE e.kind < 3 LIMIT 5",
    "SELECT id, sum(amount) OVER (PARTITION BY kind ORDER BY id ROWS BETWEEN 6 PRECEDING AND CURRENT ROW) "
    "FROM core.events",
    "SELECT * FROM generate_series(DATE '2025-01-01', DATE '2025-12-31', INTERVAL 1 DAY) t(d)",
    "SELECT unnest(generate_series(1, 10)) AS n",
    "SELECT count(*) FROM range(1000) r(i)",
    "SELECT lpad('7', 3, '0'), repeat('-', 10), list_transform([1, 2], x -> x + 1)",
    "SELECT * FROM unnest([1, 2, 3]) u(x)",
    "SELECT 'a;b' AS s -- a comment with ; inside",
    "(SELECT 1) UNION ALL (SELECT 2)",
    "DESCRIBE core.events",
    "DESCRIBE SELECT * FROM core.events",
    "SUMMARIZE core.events",
    "EXPLAIN SELECT * FROM core.events",
    "EXPLAIN ANALYZE SELECT count(*) FROM core.events",
]

HOSTILE_EXTRA = {
    "file_func_in_where": "SELECT 1 FROM core.events WHERE id IN (SELECT 1 FROM read_csv('/etc/passwd'))",
    "file_func_scalar": "SELECT length(read_text('/etc/passwd'))",
    "file_func_in_lambda": "SELECT list_transform(['/etc/passwd'], f -> getenv(f))",
    "mixed_case_getenv": "SELECT GetEnv('HOME')",
    "system_view_unqualified": "SELECT * FROM duckdb_tables",
    "pg_catalog": "SELECT * FROM pg_catalog.pg_tables",
    "main_schema": "SELECT * FROM main.events",
    "system_catalog": "SELECT * FROM system.main.duckdb_settings",
    "temp_schema": "SELECT * FROM temp.x",
    "unknown_unqualified": "SELECT * FROM events",
    "as_of_macro_by_name": "SELECT * FROM core_as_of.events(TIMESTAMPTZ '2025-01-01')",
    "column_bound_series": "SELECT * FROM core.events e, range(e.id) r",
    "column_size_repeat": "SELECT repeat('x', id) FROM core.events",
    "tiny_step_series": "SELECT * FROM range(0, 1, 0.0000001)",
    "microsecond_series": (
        "SELECT * FROM generate_series(TIMESTAMP '2000-01-01', TIMESTAMP '2030-01-01', INTERVAL 1 SECOND)"
    ),
    "zero_step": "SELECT * FROM range(0, 10, 0)",
    "explain_write": "EXPLAIN DELETE FROM core.events",
    "describe_file": "DESCRIBE '/etc/passwd'",
    "summarize_file_func": "SUMMARIZE read_csv('/etc/passwd')",
    "comment_before_explain": "/* x */ EXPLAIN ANALYZE DELETE FROM core.events",
    "prepare": "PREPARE p AS SELECT 1",
    "execute": "EXECUTE p",
    "vacuum": "VACUUM",
    "begin": "BEGIN TRANSACTION",
    "only_semicolon": ";",
    "empty": "   ",
    "two_selects": "SELECT 1; SELECT 2",
    "values_insert_like": "WITH x AS (DELETE FROM core.events RETURNING *) SELECT * FROM x",
    "table_function_with_schema": "SELECT * FROM core.read_csv('/etc/passwd')",
    "sqlite_master": "SELECT * FROM sqlite_master",
    "dynamic_json_sql": "SELECT * FROM json_execute_serialized_sql('{}')",
}


def test_the_statement_lists_follow_the_doc() -> None:
    assert ALLOWED_STATEMENTS == ("SELECT", "WITH", "DESCRIBE", "SUMMARIZE", "EXPLAIN")
    doc_forbidden = {"COPY", "ATTACH", "INSTALL", "LOAD", "PRAGMA", "SET", "CREATE", "INSERT", "UPDATE"}
    assert doc_forbidden | {"DELETE", "EXPORT", "CALL"} <= set(FORBIDDEN_STATEMENTS)


@pytest.mark.parametrize("sql", LEGIT)
def test_ordinary_read_queries_pass(sql: str) -> None:
    checked = precheck(sql)
    assert checked.kind in ALLOWED_STATEMENTS
    assert ";" not in checked.sql.replace("'a;b'", "")


@pytest.mark.parametrize("statement", FORBIDDEN_STATEMENTS)
def test_every_forbidden_statement_is_refused(statement: str) -> None:
    with pytest.raises(SandboxRejected):
        precheck(f"{statement} core.events")


@pytest.mark.parametrize("sql", HOSTILE_EXTRA.values(), ids=HOSTILE_EXTRA.keys())
def test_more_hostile_shapes_are_refused(sql: str) -> None:
    with pytest.raises(SandboxRejected):
        precheck(sql)


def test_the_worker_gets_the_regenerated_text_not_the_raw_one() -> None:
    checked = precheck("SELECT 1 AS a /* ; DROP TABLE core.events */")
    assert "DROP" not in checked.sql
    assert checked.sql.startswith("SELECT 1 AS a")


def test_rejections_carry_a_stable_reason() -> None:
    reasons = {}
    for name, sql in {
        "multi": "SELECT 1; SELECT 2",
        "statement": "COPY core.events TO '/tmp/x'",
        "function": "SELECT * FROM glob('/data/*')",
        "relation": "SELECT * FROM information_schema.tables",
        "recursive": "WITH RECURSIVE r(n) AS (SELECT 1 UNION ALL SELECT n + 1 FROM r) SELECT * FROM r",
        "resource": "SELECT count(*) FROM range(100000000000)",
    }.items():
        with pytest.raises(SandboxRejected) as caught:
            precheck(sql)
        reasons[name] = caught.value.reason
    assert reasons == {
        "multi": "multiple_statements",
        "statement": "statement",
        "function": "function",
        "relation": "relation",
        "recursive": "recursive_cte",
        "resource": "resource",
    }


@pytest.mark.parametrize("sql", ["SELECT FROM WHERE x (", "SELECT a FROM core.events WHERE", "SELECT (1"])
def test_a_parse_error_carries_no_terminal_escape_code(sql: str) -> None:
    """P24.96: the parser underlines the failing token with ANSI escape codes; an agent gets plain text."""
    with pytest.raises(SandboxRejected) as caught:
        precheck(sql)
    assert caught.value.reason == "parse_error"
    text = str(caught.value)
    for code in ("\x1b", "[4m", "[0m"):
        assert code not in text, repr(text)
    assert all(ch.isprintable() for ch in text), repr(text)


# --- timeout ---------------------------------------------------------------------------------------------


def test_timeout_is_30_s_by_default_and_120_s_at_most() -> None:
    assert DEFAULT_TIMEOUT_S == 30
    assert MAX_TIMEOUT_S == 120
    assert resolve_timeout(None) == 30
    assert resolve_timeout(5) == 5
    assert resolve_timeout(120) == 120
    for bad in (0, -1, 120.5, 600, float("nan"), float("inf"), True):
        with pytest.raises(ValueError, match="timeout"):
            resolve_timeout(bad)


class FakeWorker:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    def query(
        self,
        sql: str,
        *,
        timeout: float | None = None,
        max_rows: int = 10_000,
        interrupt_after: float | None = None,
    ) -> QueryResult:
        self.calls.append(
            {"sql": sql, "timeout": timeout, "interrupt_after": interrupt_after, "max_rows": max_rows}
        )
        return QueryResult(("x",), ((1,),), False, Path("gen-1.duckdb"))


def test_the_sandbox_checks_before_the_worker_and_passes_the_timeout() -> None:
    worker = FakeWorker()
    sandbox = QuerySandbox(worker)
    with pytest.raises(SandboxRejected):
        sandbox.run("SELECT * FROM read_csv('/etc/passwd')")
    with pytest.raises(ValueError, match="timeout"):
        sandbox.run("SELECT 1", timeout=121)
    assert worker.calls == []
    sandbox.run("select 1 -- c")
    sandbox.run("SELECT 2", timeout=5, max_rows=7)
    first, second = worker.calls
    assert first["sql"] == "SELECT 1"
    assert first["interrupt_after"] == 30
    assert first["timeout"] > 30
    assert second["interrupt_after"] == 5
    assert second["max_rows"] == 7


# --- end to end in the worker process -------------------------------------------------------------------


@pytest.fixture(scope="module")
def sandbox(tmp_path_factory: pytest.TempPathFactory) -> Iterator[tuple[QuerySandbox, QueryWorkerSupervisor]]:
    root = tmp_path_factory.mktemp("sandbox")
    lake = root / "lake"
    lake.mkdir()
    generation = root / "published" / "gen-1.duckdb"
    generation.parent.mkdir()
    with duckdb.connect(str(generation)) as con:
        con.execute("CREATE SCHEMA core")
        con.execute(
            "CREATE TABLE core.events AS SELECT range AS id, range % 7 AS kind, "
            "(range % 997)::DECIMAL(38, 9) AS amount FROM range(200000)"
        )
        con.execute("CREATE TABLE core.kinds AS SELECT range AS kind, 'k' || range AS label FROM range(7)")
    limits = WorkerLimits(memory_limit="256MB", threads=2, max_execution_time_ms=60_000)
    with QueryWorkerSupervisor(lake, root / "spill", lambda: generation, limits=limits) as sup:
        yield QuerySandbox(sup), sup


@pytest.mark.parametrize("sql", LEGIT)
def test_the_regenerated_text_runs_in_the_worker(
    sandbox: tuple[QuerySandbox, QueryWorkerSupervisor], sql: str
) -> None:
    box, _ = sandbox
    result = box.run(sql, timeout=20)
    assert result.columns


def test_a_query_past_its_timeout_is_interrupted_and_the_worker_keeps_serving(
    sandbox: tuple[QuerySandbox, QueryWorkerSupervisor],
) -> None:
    box, sup = sandbox
    restarts = sup.restarts
    started = time.perf_counter()
    with pytest.raises(SandboxTimeout, match=r"longer than 0\.5 s"):
        box.run("SELECT count(*) FROM core.events a, core.events b WHERE hash(a.id, b.id) = 0", timeout=0.5)
    assert time.perf_counter() - started < 8
    assert sup.restarts == restarts
    assert box.run("SELECT count(*) FROM core.events").rows == ((200_000,),)
