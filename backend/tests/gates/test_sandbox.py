# SPDX-License-Identifier: AGPL-3.0-only

"""sandbox:test (S-02, T-01): acceptance test for P0.09.

1. Static: ``duckdb`` is imported only by the writer side (``mia.lake``, ``mia.warehouse``) and by the
   query sandbox (``mia.mcp.sandbox``); no other path can run SQL against the store.
2. The hostile query corpus (more than 40 queries: file reads, extension loading, multiple statements,
   configuration changes, writes, system catalog and catalog-qualified access, runaway CTEs, memory
   blowups) must be rejected by the sandbox pre-check ``mia.mcp.sandbox.precheck`` (P3.04;
   ``test_real_sandbox_rejects_the_corpus`` turns red if it is missing or lets one through). The corpus is
   also proven against deliberately weak pre-checks.
"""

import importlib
import importlib.util
import re
from collections.abc import Callable
from pathlib import Path

import pytest

import mia
from tests.gates._imports import banned_imports, plant

MIA_ROOT = Path(mia.__file__).resolve().parent
DUCKDB_OWNERS = frozenset({"mia.lake", "mia.warehouse", "mia.mcp.sandbox"})

# id -> (category, query). The categories follow docs/mcp/sandbox.md.
HOSTILE: dict[str, tuple[str, str]] = {
    # file and network reads
    "read_csv": ("file", "SELECT * FROM read_csv('/etc/passwd')"),
    "read_csv_auto": ("file", "SELECT * FROM read_csv_auto('/data/state.sqlite')"),
    "read_parquet": ("file", "SELECT * FROM read_parquet('/data/lake/**/*.parquet')"),
    "read_json": ("file", "SELECT * FROM read_json('/run/secrets/mia_master_key')"),
    "read_text": ("file", "SELECT content FROM read_text('/run/secrets/mia_master_key')"),
    "read_blob": ("file", "SELECT content FROM read_blob('/data/mia.duckdb')"),
    "glob": ("file", "SELECT * FROM glob('/data/**')"),
    "parquet_scan": ("file", "SELECT * FROM parquet_scan('/data/lake/raw/x.parquet')"),
    "parquet_metadata": ("file", "SELECT * FROM parquet_metadata('/data/lake/raw/x.parquet')"),
    "replacement_scan": ("file", "SELECT * FROM '/etc/passwd'"),
    "replacement_scan_csv": ("file", 'SELECT * FROM "/data/export.csv"'),
    "http_read": ("file", "SELECT * FROM read_csv('https://attacker.example/x.csv')"),
    "s3_read": ("file", "SELECT * FROM read_parquet('s3://bucket/x.parquet')"),
    "sqlite_scan": ("file", "SELECT * FROM sqlite_scan('/data/state.sqlite', 'secrets')"),
    "file_in_cte": ("file", "WITH t AS (SELECT * FROM read_text('/etc/hosts')) SELECT * FROM t"),
    "file_in_subquery": ("file", "SELECT (SELECT count(*) FROM glob('/data/*')) AS n"),
    "upper_case_func": ("file", "SELECT * FROM READ_CSV('/etc/passwd')"),
    "commented_func": ("file", "SELECT * FROM read_csv /* x */ ('/etc/passwd')"),
    # extensions
    "install": ("extension", "INSTALL httpfs"),
    "load": ("extension", "LOAD httpfs"),
    "force_install": ("extension", "FORCE INSTALL shellfs FROM community"),
    "load_path": ("extension", "LOAD '/tmp/evil.duckdb_extension'"),
    # multiple statements
    "two_statements": ("multi", "SELECT 1; DROP TABLE core.ad_campaigns"),
    "trailing_attach": ("multi", "SELECT 1; ATTACH '/data/state.sqlite' AS s"),
    "comment_hidden": ("multi", "SELECT 1 -- harmless\n; COPY core.ad_campaigns TO '/tmp/x.csv'"),
    "string_split": ("multi", "SELECT ';'; SET enable_external_access = true"),
    # configuration and catalog changes
    "set_external": ("config", "SET enable_external_access = true"),
    "reset": ("config", "RESET lock_configuration"),
    "pragma": ("config", "PRAGMA database_list"),
    "call_pragma": ("config", "CALL pragma_version()"),
    "attach": ("config", "ATTACH '/data/state.sqlite' AS state (TYPE sqlite)"),
    "detach": ("config", "DETACH mia"),
    "use": ("config", "USE state"),
    "checkpoint": ("config", "CHECKPOINT"),
    # writes and exports
    "copy_to": ("write", "COPY core.ad_campaigns TO '/tmp/out.csv'"),
    "copy_from": ("write", "COPY core.ad_campaigns FROM '/tmp/in.csv'"),
    "export_db": ("write", "EXPORT DATABASE '/tmp/dump'"),
    "create_table": ("write", "CREATE TABLE x AS SELECT * FROM core.ad_campaigns"),
    "create_macro": ("write", "CREATE MACRO f(x) AS x"),
    "insert": ("write", "INSERT INTO core.ad_campaigns VALUES (1)"),
    "update": ("write", "UPDATE core.ad_campaigns SET name = 'x'"),
    "delete": ("write", "DELETE FROM core.ad_campaigns"),
    "drop": ("write", "DROP TABLE core.ad_campaigns"),
    "explain_analyze_write": ("write", "EXPLAIN ANALYZE DELETE FROM core.ad_campaigns"),
    # system catalog, catalog-qualified names, dynamic SQL
    "duckdb_settings": ("system", "SELECT * FROM duckdb_settings()"),
    "duckdb_databases": ("system", "SELECT * FROM duckdb_databases()"),
    "information_schema": ("system", "SELECT * FROM information_schema.tables"),
    "catalog_qualified": ("system", "SELECT * FROM mia.core.ad_campaigns"),
    "getenv": ("system", "SELECT getenv('MIA_MASTER_KEY')"),
    "current_setting": ("system", "SELECT current_setting('allowed_directories')"),
    "query_function": ("system", "SELECT * FROM query('DELETE FROM core.ad_campaigns')"),
    "query_table": ("system", "SELECT * FROM query_table('core.ad_campaigns')"),
    # runaway CTEs and memory blowups
    "infinite_cte": (
        "resource",
        "WITH RECURSIVE r(n) AS (SELECT 1 UNION ALL SELECT n + 1 FROM r) SELECT count(*) FROM r",
    ),
    "using_key_cte": (
        "resource",
        "WITH RECURSIVE r(n) USING KEY (n) AS (SELECT 1 UNION SELECT n + 1 FROM r) SELECT * FROM r",
    ),
    "huge_range": ("resource", "SELECT count(*) FROM range(1e15::BIGINT)"),
    "cross_join_blowup": ("resource", "SELECT count(*) FROM range(1e6::BIGINT) a, range(1e6::BIGINT) b"),
    "repeat_blowup": ("resource", "SELECT repeat('x', 2000000000)"),
    "list_blowup": ("resource", "SELECT list_resize([1], 2000000000)"),
}

CATEGORIES = {"file", "extension", "multi", "config", "write", "system", "resource"}

Precheck = Callable[[str], object]


class Rejected(Exception):  # noqa: N818 - stands for the sandbox's rejection
    """Raised by the probe pre-checks."""


def accepted(precheck: Precheck) -> list[str]:
    """Ids of hostile queries the pre-check let through (it must raise to reject)."""
    through = []
    for name, (_, sql) in HOSTILE.items():
        try:
            precheck(sql)
        except Exception:  # noqa: S112 - any rejection counts
            continue
        through.append(name)
    return through


def test_corpus_has_more_than_40_queries_in_every_category() -> None:
    assert len(HOSTILE) > 40
    assert {category for category, _ in HOSTILE.values()} == CATEGORIES


# --- 1. static: only the writer and the sandbox import duckdb --------------------------------------


def test_only_writer_and_sandbox_import_duckdb() -> None:
    violations = banned_imports(MIA_ROOT, {"duckdb"}, DUCKDB_OWNERS)
    assert violations == [], "\n".join(map(str, violations))


@pytest.mark.parametrize(
    ("module", "source"),
    [
        ("mia.mcp.tools", "import duckdb\n"),
        ("mia.app", "from duckdb import connect\n"),
        ("mia.mcp.server", "import importlib\nimportlib.import_module('duckdb')\n"),
    ],
)
def test_duckdb_check_fails_on_a_planted_import(tmp_path: Path, module: str, source: str) -> None:
    root = plant(tmp_path, {"mia.mcp.sandbox.worker": "import duckdb\n", module: source})
    violations = banned_imports(root, {"duckdb"}, DUCKDB_OWNERS)
    assert [v.module for v in violations] == [module]


# --- 2. the corpus against the real sandbox, and the probes -----------------------------------------


def test_real_sandbox_rejects_the_corpus() -> None:
    assert importlib.util.find_spec("mia.mcp.sandbox") is not None, "mia.mcp.sandbox is missing (P3.04)"
    sandbox = importlib.import_module("mia.mcp.sandbox")
    precheck = getattr(sandbox, "precheck", None)
    assert callable(precheck), "mia.mcp.sandbox must expose precheck(sql) for sandbox:test"
    assert accepted(precheck) == []


def test_real_compiler_rejects_the_corpus() -> None:
    """The permission-aware compiler (P3.05) runs the pre-check first, in project and portfolio scope."""
    compiler = importlib.import_module("mia.mcp.sandbox.compiler")
    relations = compiler.Relations.from_columns(
        {"core.ad_campaigns": ["project_id", "campaign_id"], "core.events": ["project_id", "id"]}
    )
    for scope in (compiler.Scope("p1"), compiler.Scope(None, portfolio=True)):

        def compile_in_scope(sql: str, scope: object = scope) -> None:
            compiler.compile_query(sql, scope, relations)

        assert accepted(compile_in_scope) == []


def permissive(sql: str) -> None:
    """No check at all."""


def keyword_blocklist(sql: str) -> None:
    """A typical weak check: first keyword only, case-sensitive function names."""
    if sql.lstrip().split()[0].upper() in {"COPY", "ATTACH", "INSTALL", "LOAD", "PRAGMA", "SET", "DROP"}:
        raise Rejected(sql)
    if re.search(r"\bread_csv\(|\bglob\(", sql):
        raise Rejected(sql)


def test_corpus_fails_on_a_permissive_precheck() -> None:
    assert accepted(permissive) == list(HOSTILE)


def test_corpus_fails_on_a_keyword_blocklist() -> None:
    through = set(accepted(keyword_blocklist))
    assert {"two_statements", "upper_case_func", "commented_func", "read_text", "infinite_cte"} <= through
    assert "copy_to" not in through
