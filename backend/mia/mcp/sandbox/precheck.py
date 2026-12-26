# SPDX-License-Identifier: AGPL-3.0-only

"""SQL pre-check of the query sandbox (S-02, docs/mcp/sandbox.md).

Every agent query passes ``precheck`` before it reaches the query worker. The check parses the text with
sqlglot (DuckDB dialect) and refuses anything that is not exactly one read statement:

- one statement only (a single trailing ``;`` is allowed);
- the statement is ``SELECT``/``WITH`` (also DuckDB's ``FROM``-first form), or ``DESCRIBE``, ``SUMMARIZE``
  or ``EXPLAIN [ANALYZE]`` of such a query (``DESCRIBE``/``SUMMARIZE`` also of a table name);
- no write, DDL, configuration, extension, attach, pragma, transaction or ``CALL`` node anywhere;
- no file, network, dynamic-SQL or system function (``read_*``, ``glob``, ``*_scan``, ``query``,
  ``getenv``, ``current_setting``, ``duckdb_*`` …), in any position and any letter case;
- table functions only ``unnest`` and ``range``/``generate_series``; the generators need literal bounds
  and together may produce at most ``MAX_GENERATED_ROWS`` rows; size arguments of ``repeat``, ``lpad``,
  ``rpad``, ``list_resize`` and ``array_resize`` are literals up to ``MAX_GENERATED_SIZE``;
- no recursive CTE (its termination cannot be checked before it runs);
- relations are ``<schema>.<table>`` with a schema of the published generation (``raw``, ``core``,
  ``hist``, ``link``, ``meta``) or the name of a CTE of the same query; catalog-qualified names, system
  schemas, quoted file paths (replacement scans) and other names are refused.

The worker runs the **regenerated** text of the parsed tree (``Checked.sql``), never the agent's raw text,
so a comment or a construct the two parsers read differently cannot smuggle a second meaning past the
check. The locked DuckDB settings of the worker (``mia.warehouse.worker``) stay the last line of defence;
the project scope and the function allowlist of the permission-aware compiler (P3.05) build on this check.
"""

import math
import re
from dataclasses import dataclass
from datetime import datetime
from typing import Final

import sqlglot
from sqlglot import exp
from sqlglot.errors import SqlglotError
from sqlglot.tokenizer_core import Token, TokenType

DIALECT: Final = "duckdb"
MAX_SQL_CHARS: Final = 64_000
MAX_GENERATED_ROWS: Final = 10_000_000
MAX_GENERATED_SIZE: Final = 1_000_000

ALLOWED_STATEMENTS: Final = ("SELECT", "WITH", "DESCRIBE", "SUMMARIZE", "EXPLAIN")
"""The allowed statement list; DuckDB's ``FROM``-first query is a ``SELECT``."""

FORBIDDEN_STATEMENTS: Final = (
    "COPY", "ATTACH", "DETACH", "INSTALL", "LOAD", "PRAGMA", "SET", "RESET", "CREATE", "INSERT", "UPDATE",
    "DELETE", "DROP", "ALTER", "EXPORT", "IMPORT", "CALL", "USE", "CHECKPOINT", "VACUUM", "PREPARE",
    "EXECUTE", "BEGIN", "COMMIT", "ROLLBACK",
)  # fmt: skip

SCHEMAS: Final = frozenset({"raw", "core", "hist", "link", "meta"})
"""The schemas of a published generation (docs/mcp/sandbox.md)."""
SYSTEM_SCHEMAS: Final = frozenset({"information_schema", "pg_catalog", "main", "system", "temp"})
"""DuckDB's own schemas: refused like any other, with a pointer to the catalog (P14.07)."""
AS_OF_SCHEMA: Final = "core_as_of"
"""The ``as_of`` table macros (``mia.warehouse.asof``, P7.06): never in agent text, only in compiled text."""

TABLE_FUNCTIONS: Final = frozenset({"unnest", "generate_series", "range"})

FORBIDDEN_FUNCTIONS: Final = frozenset({
    "glob", "query", "query_table", "getenv", "current_setting", "which_secret", "sniff_csv",
    "checkpoint", "force_checkpoint", "json_execute_serialized_sql", "load_aws_credentials",
    "enable_logging", "disable_logging", "truncate_duckdb_logs", "repeat_row",
})  # fmt: skip
FORBIDDEN_PREFIXES: Final = (
    "read_", "parquet_", "sqlite_", "duckdb_", "pragma_", "iceberg_", "delta_", "postgres_", "mysql_",
    "http", "ducklake_", "arrow_scan", "json_execute",
)  # fmt: skip
FORBIDDEN_SUFFIXES: Final = ("_scan",)

_PREFIX = re.compile(r"\A\s*(EXPLAIN(?:\s+ANALYZE)?|DESCRIBE|SUMMARIZE)\s+(.*)\Z", re.IGNORECASE | re.DOTALL)
_IDENT = re.compile(r"\A[A-Za-z_][A-Za-z0-9_]*\Z")

_NODE_NAMES: Final = (
    "Command", "Create", "Insert", "Update", "Delete", "Drop", "Copy", "Attach", "Detach", "Set",
    "SetItem", "Pragma", "Use", "Install", "Merge", "Alter", "Transaction", "Commit", "Rollback",
    "Describe", "Summarize", "LoadData", "Export", "Analyze",
)  # fmt: skip
_FORBIDDEN_NODES: Final = tuple(
    t for t in (getattr(exp, n, None) for n in _NODE_NAMES) if isinstance(t, type)
)

_SECONDS: Final = {
    "microsecond": 1e-6, "millisecond": 1e-3, "second": 1, "minute": 60, "hour": 3600, "day": 86_400,
    "week": 604_800, "month": 28 * 86_400, "quarter": 89 * 86_400, "year": 365 * 86_400,
}  # fmt: skip


class SandboxRejected(ValueError):  # noqa: N818 - names the outcome the agent sees
    """The query is not allowed in the sandbox; ``reason`` is a stable code, the message says why."""

    def __init__(self, reason: str, message: str) -> None:
        super().__init__(f"{reason}: {message}")
        self.reason = reason
        self.message = message


@dataclass(frozen=True)
class Checked:
    """A query that passed the pre-check."""

    kind: str  # one of ALLOWED_STATEMENTS
    sql: str  # the regenerated text the worker runs
    tree: exp.Expr  # the parsed query (for DESCRIBE/SUMMARIZE of a table: the table)
    head: str = ""  # the statement keyword before ``tree`` ("EXPLAIN ANALYZE", "DESCRIBE" …); "" for a query


def precheck(sql: str, *, as_of_macros: bool = False) -> Checked:
    """Check one agent query; raise ``SandboxRejected`` unless it is a single allowed read statement.

    ``as_of_macros`` is for the compiler's own output only (``QuerySandbox.run`` of a compiled ``as_of``
    query): it also lets through ``core_as_of.<table>(CAST('<instant>' AS TIMESTAMPTZ))`` and nothing else
    of that schema. Agent text is always checked without it.
    """
    if not isinstance(sql, str) or not sql.strip():
        raise SandboxRejected("empty", "the query is empty")
    if len(sql) > MAX_SQL_CHARS:
        raise SandboxRejected("too_long", f"the query is longer than {MAX_SQL_CHARS} characters")
    prefix = _PREFIX.match(sql)
    if prefix is None:
        tree = _parse_query(sql)
        _check_tree(tree, as_of_macros)
        kind = "WITH" if tree.args.get("with_") or tree.args.get("with") else "SELECT"
        return Checked(kind, tree.sql(dialect=DIALECT, comments=False), tree)
    head = " ".join(prefix.group(1).upper().split())
    rest = prefix.group(2)
    kind = head.split()[0]
    if kind in {"DESCRIBE", "SUMMARIZE"} and not _looks_like_query(rest):
        table = _parse_table(rest)
        _check_tree(table, as_of_macros)
        return Checked(kind, f"{head} {table.sql(dialect=DIALECT, comments=False)}", table, head)
    tree = _parse_query(rest)
    _check_tree(tree, as_of_macros)
    return Checked(kind, f"{head} {tree.sql(dialect=DIALECT, comments=False)}", tree, head)


# --- parsing ---------------------------------------------------------------------------------------------


def _tokens(sql: str) -> list[Token]:
    try:
        tokens = sqlglot.tokenize(sql, read=DIALECT)
    except SqlglotError as exc:
        raise SandboxRejected("parse_error", _short(exc)) from None
    if not tokens:
        raise SandboxRejected("empty", "the query is empty")
    for token in tokens:
        if token.token_type == TokenType.COMMAND:
            raise SandboxRejected("statement", f"{token.text.upper()} is not an allowed statement")
    semicolons = [i for i, t in enumerate(tokens) if t.token_type == TokenType.SEMICOLON]
    if semicolons and semicolons != [len(tokens) - 1]:
        raise SandboxRejected("multiple_statements", "only one statement is allowed")
    if semicolons and len(tokens) == 1:
        raise SandboxRejected("empty", "the query is empty")
    return tokens


def _looks_like_query(sql: str) -> bool:
    tokens = _tokens(sql)
    return tokens[0].token_type in {TokenType.SELECT, TokenType.WITH, TokenType.FROM, TokenType.L_PAREN}


def _first_word(sql: str) -> str:
    tokens = _tokens(sql)
    return str(tokens[0].text).upper()


def _parse_query(sql: str) -> exp.Query:
    first = _first_word(sql)
    if first in FORBIDDEN_STATEMENTS:
        raise SandboxRejected("statement", f"{first} is not an allowed statement")
    try:
        parsed = sqlglot.parse(sql, read=DIALECT, error_level=sqlglot.ErrorLevel.RAISE)
    except SqlglotError as exc:
        raise SandboxRejected("parse_error", _short(exc)) from None
    statements = [p for p in parsed if p is not None]
    if len(statements) != 1:
        raise SandboxRejected("multiple_statements", "only one statement is allowed")
    tree = statements[0]
    if not isinstance(tree, exp.Query):
        allowed = ", ".join(ALLOWED_STATEMENTS)
        raise SandboxRejected("statement", f"only {allowed} statements are allowed")
    return tree


def _parse_table(sql: str) -> exp.Table:
    _tokens(sql)
    try:
        table = sqlglot.parse_one(sql.rstrip().rstrip(";"), read=DIALECT, into=exp.Table)
    except SqlglotError as exc:
        raise SandboxRejected("parse_error", _short(exc)) from None
    if not isinstance(table, exp.Table) or not isinstance(table.this, exp.Identifier):
        raise SandboxRejected("statement", "DESCRIBE and SUMMARIZE take a query or a table name")
    return table


_TERMINAL_ESCAPE: Final = re.compile(r"\x1b(?:\[[0-?]*[ -/]*[@-~]|[@-_])")
"""An ANSI/VT escape sequence (CSI or a two-byte one): sqlglot underlines the failing token with them."""


def _short(exc: Exception) -> str:
    """The parser's message on one line, without terminal escape codes or other control characters
    (P24.96): an agent and the audit row get plain text."""
    plain = _TERMINAL_ESCAPE.sub("", str(exc))
    plain = "".join(ch if ch.isprintable() else " " for ch in plain)
    return " ".join(plain.split())[:200]


# --- the tree walk ---------------------------------------------------------------------------------------


def _check_tree(tree: exp.Expr, as_of_macros: bool = False) -> None:
    ctes = {cte.alias_or_name.lower() for cte in tree.find_all(exp.CTE)}
    generated = 1.0
    for node in tree.walk():
        if isinstance(node, _FORBIDDEN_NODES):
            raise SandboxRejected("statement", f"{node.key.upper()} is not allowed in a query")
        if isinstance(node, exp.With) and node.args.get("recursive"):
            raise SandboxRejected("recursive_cte", "recursive CTEs are not allowed")
        if isinstance(node, exp.Table):
            _check_relation(node, ctes, as_of_macros)
        if isinstance(node, exp.Func):
            _check_function(node)
            if isinstance(node, exp.GenerateSeries):
                generated *= _series_rows(node)
                if generated > MAX_GENERATED_ROWS:
                    raise SandboxRejected(
                        "resource", f"generated series may produce at most {MAX_GENERATED_ROWS} rows"
                    )


def _function_names(node: exp.Func) -> set[str]:
    if isinstance(node, exp.Anonymous):
        return {str(node.name).lower()}
    return {node.sql_name().lower(), *(n.lower() for n in type(node).sql_names())}


def _forbidden(name: str) -> bool:
    return (
        name in FORBIDDEN_FUNCTIONS
        or name.startswith(FORBIDDEN_PREFIXES)
        or name.endswith(FORBIDDEN_SUFFIXES)
    )


def _check_function(node: exp.Func) -> None:
    names = _function_names(node)
    for name in names:
        if _forbidden(name):
            raise SandboxRejected("function", f"function {name} is not allowed")
    if isinstance(node, exp.Repeat):
        _size_arg(node.args.get("times"), "repeat")
    elif isinstance(node, exp.Pad):
        _size_arg(node.args.get("expression"), "lpad/rpad")
    elif isinstance(node, exp.Anonymous) and names & {"list_resize", "array_resize"}:
        args = node.expressions
        _size_arg(args[1] if len(args) > 1 else None, next(iter(names)))


def _is_as_of_macro(table: exp.Table) -> bool:
    """``core_as_of.<table>(CAST('<string>' AS TIMESTAMPTZ))`` exactly, as the compiler writes it."""
    db, source = table.args.get("db"), table.this
    if table.args.get("catalog") is not None or not isinstance(db, exp.Identifier):
        return False
    if str(db.this).lower() != AS_OF_SCHEMA or not isinstance(source, exp.Anonymous):
        return False
    if not _IDENT.match(str(source.name)) or len(source.expressions) != 1:
        return False
    arg = source.expressions[0]
    return (
        isinstance(arg, exp.Cast)
        and isinstance(arg.this, exp.Literal)
        and arg.this.is_string
        and arg.to.is_type(exp.DataType.Type.TIMESTAMPTZ)
    )


def _check_relation(table: exp.Table, ctes: set[str], as_of_macros: bool = False) -> None:
    source = table.this
    if isinstance(source, exp.Func):
        if as_of_macros and _is_as_of_macro(table):
            return
        names = _function_names(source)
        if table.args.get("db") or table.args.get("catalog") or not names & TABLE_FUNCTIONS:
            raise SandboxRejected("function", f"table function {min(names)} is not allowed")
        return
    if not isinstance(source, exp.Identifier):
        raise SandboxRejected("relation", "only schema-qualified table names are allowed")
    name = str(source.this)
    if table.args.get("catalog") is not None:
        raise SandboxRejected("relation", "catalog-qualified names are not allowed")
    if not _IDENT.match(name):
        raise SandboxRejected("relation", "table names must be plain identifiers (no file paths)")
    db = table.args.get("db")
    if db is None:
        if name.lower() in ctes:
            return
        schemas = ", ".join(sorted(SCHEMAS))
        raise SandboxRejected("relation", f"use a schema-qualified name for {name} ({schemas})")
    schema = str(db.this) if isinstance(db, exp.Identifier) else ""
    if schema.lower() in SYSTEM_SCHEMAS:
        raise SandboxRejected(
            "relation",
            f"{schema.lower()}.{name.lower()} is not readable from the sandbox; table and column names are "
            "in meta.datasets and meta.columns (readable in every scope) or catalog_list/catalog_describe",
        )
    if not _IDENT.match(schema) or schema.lower() not in SCHEMAS:
        raise SandboxRejected("relation", f"schema {schema or db.sql()} is not available")


# --- literal sizes ---------------------------------------------------------------------------------------


def _number(node: exp.Expression | None) -> float | None:
    while isinstance(node, (exp.Cast, exp.Paren)):
        node = node.this
    if isinstance(node, exp.Neg):
        inner = _number(node.this)
        return None if inner is None else -inner
    if isinstance(node, exp.Literal) and not node.is_string:
        try:
            return float(node.this)
        except ValueError:
            return None
    return None


def _moment(node: exp.Expression | None) -> datetime | None:
    if isinstance(node, exp.Cast) and isinstance(node.this, exp.Literal) and node.this.is_string:
        try:
            return datetime.fromisoformat(str(node.this.this).strip()[:26]).replace(tzinfo=None)
        except ValueError:
            return None
    return None


def _interval_seconds(node: exp.Expression | None) -> float | None:
    if not isinstance(node, exp.Interval):
        return None
    amount = _number(node.this)
    if amount is None and isinstance(node.this, exp.Literal):
        parts = str(node.this.this).split()
        amount = float(parts[0]) if parts and re.fullmatch(r"-?\d+(\.\d+)?", parts[0]) else None
    unit = node.args.get("unit")
    unit_name = (unit.name if unit is not None else "").lower().rstrip("s")
    if amount is None or unit_name not in _SECONDS:
        return None
    return amount * _SECONDS[unit_name]


def _series_rows(node: exp.GenerateSeries) -> float:
    start, end, step = node.args.get("start"), node.args.get("end"), node.args.get("step")
    lo, hi = _number(start), _number(end)
    if lo is not None and hi is not None:
        stride = 1.0 if step is None else _number(step)
        if stride is None or stride == 0:
            raise SandboxRejected("resource", "series steps must be non-zero literals")
        return max(0.0, math.floor((hi - lo) / stride)) + 1
    t0, t1 = _moment(start), _moment(end)
    seconds = _interval_seconds(step)
    if t0 is not None and t1 is not None and seconds is not None:
        if seconds == 0:
            raise SandboxRejected("resource", "series steps must be non-zero literals")
        return max(0.0, math.floor((t1 - t0).total_seconds() / seconds)) + 1
    raise SandboxRejected("resource", "range and generate_series need literal bounds and step")


def _size_arg(node: exp.Expression | None, function: str) -> None:
    size = _number(node)
    if size is None or size > MAX_GENERATED_SIZE:
        raise SandboxRejected(
            "resource", f"the size argument of {function} must be a literal up to {MAX_GENERATED_SIZE}"
        )
