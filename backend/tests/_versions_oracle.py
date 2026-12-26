# SPDX-License-Identifier: AGPL-3.0-only

"""The as-of oracle of ``hist.<fact>_versions`` (P7.15, ADR-0026, docs/data/hist-layer.md).

``core_as_of.<table>(T)`` must equal the ``core`` model run over the pulls made up to ``T``. The oracle runs
the very ``core`` model text against ``raw`` views cut at every published ``pulled_at`` (``raw.*`` rows and
``raw.published_pulls`` with ``pulled_at <= T``) and compares the result with the versions whose interval
contains ``T``; the open versions must equal the built ``core`` table. ``retracted_at`` is checked against
the same series: a key no longer in ``core`` is absent since the last instant it left ``core``, never before
the row's own pull, and identical rows share the earliest such instant (``mia.lake.replacement.resolve``).

Lookups that are not the fact's own pulls (the newest App Store app list, the Apple Ads campaign snapshots
naming an app) and columns that hold the current knowledge of all observations are documented as current in
``hist`` (like ``project_id``), so the oracle reads those lookups uncut and leaves those columns out.
"""

import re
from collections.abc import Iterable, Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final

import duckdb

from mia.connectors.registry import raw_replacements
from mia.lake.replacement import INFINITY
from mia.warehouse.graph import Model, load_models, models_dir
from mia.warehouse.raw import rebuild_warehouse
from mia.warehouse.raw_current import CURRENT_SUFFIX, current_sql

LOOKUP_VIEWS: Final = frozenset({"app_store_connect__apps", "apple_ads__campaigns"})
"""Raw views a fact model reads as a current lookup, never cut at an instant."""
CURRENT_COLUMNS: Final[Mapping[str, frozenset[str]]] = {
    # the reviewer's name and the submit time come from whichever observation of a Play review reports them
    "store_reviews": frozenset({"reviewer_nickname", "created_at"}),
}
PROVENANCE: Final = frozenset({"pulled_at", "pull_id", "source_revision"})
_RAW: Final = re.compile(r"\braw\s*\.\s*([A-Za-z_][A-Za-z0-9_]*)\b", re.I)


def _norm(v: Any) -> Any:
    if isinstance(v, datetime):
        v = v if v.tzinfo else v.replace(tzinfo=UTC)
        return INFINITY if v == INFINITY else v
    return v


def _key(row: Iterable[Any]) -> str:
    return repr(tuple(_norm(v) for v in row))


def versioned_tables(conn: duckdb.DuckDBPyConnection) -> list[str]:
    """The ``core`` tables with an interval-carrying ``hist.<table>_versions`` in the attached ``w``."""
    found = conn.execute(
        "SELECT table_name FROM duckdb_columns() WHERE database_name = 'w' AND schema_name = 'hist'"
        " AND table_name LIKE '%\\_versions' ESCAPE '\\' AND column_name = 'valid_from'"
    ).fetchall()
    return sorted(str(r[0]).removesuffix("_versions") for r in found)


def check_versions(db: Path, tables: Iterable[str] | None = None) -> dict[str, int]:
    """Assert the oracle for every versioned table (or ``tables``); returns the checked instants per table."""
    conn = duckdb.connect()
    try:
        conn.execute(f"ATTACH '{db}' AS w (READ_ONLY)")
        conn.execute("CREATE SCHEMA memory.asof_raw")
        conn.execute("CREATE SCHEMA memory.asof_rows")
        conn.execute("USE w")
        names = versioned_tables(conn) if tables is None else list(tables)
        models = load_models(models_dir()).models
        instants = [
            r[0]
            for r in conn.execute("SELECT DISTINCT pulled_at FROM raw.published_pulls ORDER BY 1").fetchall()
        ]
        held: set[str] = set()
        return {name: _check(conn, name, models[f"core.{name}"], instants, held) for name in names}
    finally:
        conn.close()


def _check(
    conn: duckdb.DuckDBPyConnection, table: str, model: Model, instants: list[Any], held: set[str]
) -> int:
    """``held``: the raw views whose rows this connection already holds in ``memory.asof_rows``. Each view is
    read from the lake once, not at every instant of every table; the cut views select from those rows."""
    keys = model.keys
    views = sorted(i.partition(".")[2] for i in model.inputs if i.startswith("raw."))
    # a __current view is rebuilt at each instant from its cut raw view and pulls (P14.18), never row-cut
    current = [v for v in views if v.endswith(CURRENT_SUFFIX)]
    views = sorted(
        {v for v in views if v not in current}
        | {v.removesuffix(CURRENT_SUFFIX) for v in current}
        | ({"published_pulls"} if current else set())
    )
    cut = _RAW.sub(lambda m: f"memory.asof_raw.{m.group(1).lower()}", model.sql)
    core_cols = [
        str(r[0])
        for r in conn.execute(
            "SELECT column_name FROM duckdb_columns() WHERE database_name = 'w' AND schema_name = 'core'"
            " AND table_name = ? ORDER BY column_index",
            [table],
        ).fetchall()
    ]
    compared = [c for c in core_cols if c not in CURRENT_COLUMNS.get(table, frozenset())]
    select = ", ".join(f'"{c}"' for c in compared)
    versions = f"w.hist.{table}_versions"

    # the open versions are core (the SQL below is built from catalog names and model text, never from input)
    _same(
        conn,
        f"SELECT {select} FROM w.core.{table}",  # noqa: S608
        f"SELECT {select} FROM {versions} WHERE valid_to = 'infinity'",  # noqa: S608
        f"{table}: open versions vs core",
    )
    bad = conn.execute(
        f"SELECT count(*) FROM {versions}"  # noqa: S608
        " WHERE (valid_from IS NULL) <> (valid_to IS NULL) OR valid_from > valid_to"
    ).fetchone()
    assert bad == (0,), f"{table}: malformed intervals"

    replacements = raw_replacements() if current else {}
    lookups = ", ".join(repr(x) for x in sorted(LOOKUP_VIEWS))
    key_idx = [compared.index(k) for k in keys]
    present: list[set[str]] = []
    for v in views:
        if v not in held:
            conn.execute(f"CREATE TABLE memory.asof_rows.{v} AS SELECT * FROM w.raw.{v}")  # noqa: S608
            held.add(v)
    for t in instants:
        at = f"CAST('{t.isoformat()}' AS TIMESTAMPTZ)"
        for v in views:
            if v in LOOKUP_VIEWS:
                where = ""
            elif v == "published_pulls":
                where = f" WHERE pulled_at <= {at} OR (source || '__' || stream) IN ({lookups})"
            else:
                where = f" WHERE pulled_at <= {at}"
            view = f"CREATE OR REPLACE VIEW memory.asof_raw.{v} AS SELECT * FROM memory.asof_rows.{v}{where}"  # noqa: S608
            conn.execute(view)
        for v in current:
            base = v.removesuffix(CURRENT_SUFFIX)
            source, _, stream = base.partition("__")
            cols = [str(r[0]) for r in conn.execute(f"DESCRIBE memory.asof_raw.{base}").fetchall()]
            body = current_sql(base, source, stream, replacements[base], cols, schema="memory.asof_raw")
            conn.execute(f"CREATE OR REPLACE VIEW memory.asof_raw.{v} AS {body}")
        # the model runs once per instant; both directions of the comparison and the keys read its rows
        conn.execute(f"CREATE OR REPLACE TEMP TABLE asof_expected AS SELECT {select} FROM ({cut}) AS m")  # noqa: S608
        expected = "SELECT * FROM temp.asof_expected"
        got = f"SELECT {select} FROM {versions} WHERE valid_from <= {at} AND valid_to > {at}"  # noqa: S608
        _same(conn, expected, got, f"{table} as of {t}")
        present.append({_key(r[i] for i in key_idx) for r in conn.execute(expected).fetchall()})

    # retracted_at from the series: a key no longer in core is absent since the last instant it left core
    left: dict[str, Any] = {}
    for i in range(1, len(present)):
        for k in present[i - 1] - present[i]:
            left[k] = instants[i]
    final = present[-1] if present else set()
    value_cols = [c for c in core_cols if c not in PROVENANCE]
    quoted = ", ".join(f'"{c}"' for c in value_cols)
    rows = conn.execute(f"SELECT {quoted}, pulled_at, retracted_at FROM {versions}").fetchall()  # noqa: S608
    vkey_idx = [value_cols.index(k) for k in keys]
    expected_at: dict[str, Any] = {}
    for r in rows:
        k = _key(r[i] for i in vkey_idx)
        if k in final:
            continue
        pulled = _norm(r[-2])
        since = max(_norm(left.get(k, pulled)), pulled)
        ident = _key(r[: len(value_cols)])
        expected_at[ident] = min(expected_at.get(ident, since), since)
    for r in rows:
        k = _key(r[i] for i in vkey_idx)
        want = None if k in final else expected_at[_key(r[: len(value_cols)])]
        assert _norm(r[-1]) == want, f"{table}: retracted_at {r[-1]!r} != {want!r} for {r!r}"
    return len(instants)


def _same(conn: duckdb.DuckDBPyConnection, a: str, b: str, what: str) -> None:
    extra = conn.execute(f"SELECT * FROM (({a}) EXCEPT ALL ({b})) LIMIT 5").fetchall()  # noqa: S608
    missing = conn.execute(f"SELECT * FROM (({b}) EXCEPT ALL ({a})) LIMIT 5").fetchall()  # noqa: S608
    assert (extra, missing) == ([], []), f"{what}: only in expected {extra!r}; only in versions {missing!r}"


def rebuild_checked(lake: Path, target: Path, *args: Any, **kwargs: Any) -> Any:
    """``rebuild_warehouse`` followed by the oracle over every versioned table of the new warehouse."""
    result = rebuild_warehouse(lake, target, *args, **kwargs)
    check_versions(target)
    return result
