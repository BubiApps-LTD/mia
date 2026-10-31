# SPDX-License-Identifier: AGPL-3.0-only

"""SP-07 spike: how ``sql_query(as_of => TIMESTAMP)`` should read past ``core`` state (DuckDB 2.0.0).

``as_of`` must return what ``core`` would have been if only the pulls made up to that instant existed: the
V-02 replacement rule applied to the complete pulls with ``pulled_at <= as_of`` (precedence by the source's
own revision, truncated pulls never visible, empty scopes empty, retracted rows gone). The harness builds a
demo-shaped ``replace_scope`` fact (account x day scopes re-pulled daily over a correction window, with
truncated pulls, out-of-order stale downloads, disappearing rows and empty scopes) and compares four designs:

- ``resolve``: a table macro that applies the replacement rule at query time over ``meta.pull_scopes``
  and ``hist.ad_daily_versions`` (no extra build step).
- ``macro``: the writer derives a validity interval (``valid_from``/``valid_to``) for every version while
  building ``hist`` and stores the versions sorted by ``valid_to``; a table macro
  ``core_as_of.ad_daily(ts)`` filters on the interval.
- ``redirect``: the same storage behind views in a shadow schema that read ``getvariable('mia_as_of')``;
  the worker sets the variable and the compiler swaps ``core`` for the shadow schema.
- ``ducklake``: replay of the pulls into a DuckLake table, one snapshot per pull, read with
  ``AT (VERSION => n)`` (``load --ducklake-days N``; needs the extension download, so not in the test
  suite).

``python -m spikes.sp07 load --scale 10`` produced the numbers in ADR-0026;
``tests/spikes/test_sp07_as_of.py`` checks correctness against an independent Python oracle and the
scan property at a small scale.
The store holds only source-shaped raw values (U-01): agent queries aggregate, MIA does not.
"""

import argparse
import json
import shutil
import statistics
import sys
import time
from collections.abc import Callable, Iterable
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta
from functools import partial
from pathlib import Path
from typing import Any

import duckdb

from spikes.sp01 import Writer, open_worker, sql_str

START = "2024-11-01"
VAR = "mia_as_of"

# Columns ``core.ad_daily`` exposes (provenance included: U-03/V-02).
CORE_COLUMNS = (
    "account_id, source_date, campaign_id, country, spend, currency, installs, "
    "pull_id, pulled_at, source_revision"
)

# Agent-style queries; ``{t}`` is the relation the compiler substitutes for ``core.ad_daily``.
QUERIES: dict[str, str] = {
    "spend_by_account_month": (
        "SELECT account_id, currency, date_trunc('month', source_date) AS m, sum(spend) "
        "FROM {t} GROUP BY ALL ORDER BY ALL"
    ),
    "installs_top_countries_90d": (
        "SELECT country, sum(installs) AS n FROM {t} WHERE source_date >= {d90} "
        "GROUP BY country ORDER BY n DESC, country LIMIT 10"
    ),
    "one_account_day": (
        "SELECT campaign_id, country, spend, installs, pull_id FROM {t} "
        "WHERE account_id = 'acct-1' AND source_date = {d1} ORDER BY ALL"
    ),
}


@dataclass(frozen=True, slots=True)
class Shape:
    accounts: int = 6
    days: int = 730
    campaigns: int = 8
    countries: int = 20
    window: int = 7  # correction window: each day is re-pulled on this many consecutive days


def shape_for(scale: int) -> Shape:
    return Shape(campaigns=8 * scale)


# ---------------------------------------------------------------- store (writer side)


def build_store(con: duckdb.DuckDBPyConnection, shape: Shape) -> dict[str, int]:
    """Create pulls, ``hist`` versions with validity intervals, ``core`` and the as-of access paths."""
    a, d, w = shape.accounts, shape.days, shape.window
    con.execute(
        "CREATE SCHEMA IF NOT EXISTS meta; CREATE SCHEMA IF NOT EXISTS hist; CREATE SCHEMA IF NOT EXISTS core"
    )
    # One pull per account and pull day covers the last ``window`` days. A few re-downloads return a stale
    # revision (out-of-order download), some pulls are truncated (never published), and the content of a
    # scope is a function of the revision, so a wrong winner is visible in the values.
    con.execute(
        f"""CREATE TEMP TABLE gen AS
        WITH g AS (
            SELECT a, d, k, d + k AS pd FROM range({a}) t(a), range({d}) u(d), range({w}) v(k)
            WHERE d + k < {d}
        ), r AS (
            SELECT *, CASE WHEN k >= 2 AND hash(a, d, k, 'stale') % 13 = 0 THEN pd - 2 ELSE pd END AS rev
            FROM g
        )
        SELECT a, d, rev, least(rev - d, 4) AS v,
               'acct-' || a AS account_id, DATE '{START}' + d::INTEGER AS source_date,
               'pull-' || a || '-' || pd AS pull_id, rev::BIGINT AS source_revision,
               TIMESTAMPTZ '{START} 06:00:00+00' + to_days(pd::INTEGER) + to_minutes((a * 37)::INTEGER)
                   AS pulled_at,
               hash(a, pd, 'truncated') % 17 <> 0 AS complete,
               hash(a, d, 'empty') % 29 = 0 AND least(rev - d, 4) >= 4 AS empty_scope
        FROM r"""
    )
    con.execute(
        """CREATE TABLE meta.pull_scopes AS
        SELECT pull_id, account_id, source_date, source_revision, pulled_at, complete FROM gen
        ORDER BY pulled_at, account_id, source_date"""
    )
    con.execute(
        f"""CREATE TEMP TABLE raw_rows AS
        SELECT g.account_id, g.source_date, 'cmp-' || g.a || '-' || c AS campaign_id,
               'C' || lpad(n::VARCHAR, 2, '0') AS country,
               ((hash(g.a, g.d, c, n, g.v) % 10000000)::DECIMAL(38, 9) * 0.01)::DECIMAL(38, 9) AS spend,
               ['USD', 'EUR', 'TRY'][g.a % 3 + 1] AS currency,
               (hash(g.a, g.d, c, n, g.v, 'i') % 500)::BIGINT AS installs,
               g.pull_id, g.pulled_at, g.source_revision
        FROM gen g, range({shape.campaigns}) x(c), range({shape.countries}) y(n)
        WHERE g.complete AND NOT g.empty_scope AND NOT (g.v >= 3 AND hash(g.a, g.d, c, n, 'gone') % 11 = 0)"""
    )
    # Validity per scope: a complete pull becomes the visible version of its scope when it beats every
    # earlier-pulled candidate by (source_revision, pulled_at, pull_id); it stays visible until the next
    # such pull. Stale downloads never win, so they get no interval.
    con.execute(
        """CREATE TEMP TABLE validity AS
        WITH c AS (
            SELECT account_id, source_date, pull_id, pulled_at,
                   {'r': source_revision, 'p': pulled_at, 'i': pull_id} AS prec
            FROM meta.pull_scopes WHERE complete
        ), r AS (
            SELECT *, max(prec) OVER (PARTITION BY account_id, source_date ORDER BY prec.p, prec.r, pull_id
                                      ROWS BETWEEN UNBOUNDED PRECEDING AND 1 PRECEDING) AS best_before
            FROM c
        ), wins AS (SELECT * FROM r WHERE best_before IS NULL OR prec > best_before)
        SELECT account_id, source_date, pull_id, pulled_at AS valid_from,
               coalesce(lead(pulled_at) OVER (PARTITION BY account_id, source_date
                                              ORDER BY pulled_at, pull_id),
                        'infinity'::TIMESTAMPTZ) AS valid_to
        FROM wins"""
    )
    # Sorted by valid_to: zone maps skip the superseded versions for a recent as_of, and the current
    # versions (valid_to = infinity) stay in date order.
    con.execute(
        """CREATE TABLE hist.ad_daily_versions AS
        SELECT r.*, v.valid_from, v.valid_to
        FROM raw_rows r LEFT JOIN validity v USING (account_id, source_date, pull_id)
        ORDER BY v.valid_to NULLS FIRST, r.source_date, r.account_id"""
    )
    con.execute(
        f"""CREATE MACRO core.resolve_ad_daily(ts) AS TABLE
        WITH w AS (
            SELECT account_id, source_date,
                   arg_max(pull_id, {{'r': source_revision, 'p': pulled_at, 'i': pull_id}}) AS pull_id
            FROM meta.pull_scopes WHERE complete AND pulled_at <= ts GROUP BY ALL
        )
        SELECT {", ".join("h." + c.strip() for c in CORE_COLUMNS.split(","))}
        FROM hist.ad_daily_versions h SEMI JOIN w
          ON h.account_id = w.account_id AND h.source_date = w.source_date AND h.pull_id = w.pull_id"""
    )
    con.execute(
        f"""CREATE TABLE core.ad_daily AS
        SELECT {CORE_COLUMNS} FROM core.resolve_ad_daily('infinity'::TIMESTAMPTZ)
        ORDER BY source_date, account_id, campaign_id, country"""
    )
    con.execute("CREATE SCHEMA IF NOT EXISTS core_as_of; CREATE SCHEMA IF NOT EXISTS core_as_of_var")
    con.execute(
        f"""CREATE MACRO core_as_of.ad_daily(ts) AS TABLE
        SELECT {CORE_COLUMNS} FROM hist.ad_daily_versions WHERE valid_from <= ts AND valid_to > ts"""
    )
    con.execute(
        f"""CREATE VIEW core_as_of_var.ad_daily AS
        SELECT {CORE_COLUMNS} FROM hist.ad_daily_versions
        WHERE valid_from <= getvariable('{VAR}') AND valid_to > getvariable('{VAR}')"""
    )
    con.execute("DROP TABLE gen; DROP TABLE raw_rows; DROP TABLE validity")
    con.execute("CHECKPOINT")
    counts: dict[str, int] = {}
    for t in ("meta.pull_scopes", "hist.ad_daily_versions", "core.ad_daily"):
        row = con.execute(f"SELECT count(*) FROM {t}").fetchone()
        counts[t] = int(row[0]) if row else 0
    return counts


# ---------------------------------------------------------------- as-of access (worker side)


def ts_literal(ts: datetime | str) -> str:
    """A UTC instant as a SQL literal; ``datetime`` values are naive UTC (no ``pytz`` in the image)."""
    value = ts.isoformat(sep=" ") + "+00" if isinstance(ts, datetime) else ts
    return f"TIMESTAMPTZ {sql_str(value)}"


def relation(design: str, ts: datetime | str | None) -> str:
    """What the compiler substitutes for ``core.ad_daily`` in an agent query."""
    if ts is None or design == "core":
        return "core.ad_daily"
    if design == "resolve":
        return f"core.resolve_ad_daily({ts_literal(ts)})"
    if design == "macro":
        return f"core_as_of.ad_daily({ts_literal(ts)})"
    if design == "redirect":
        return "core_as_of_var.ad_daily"
    raise ValueError(design)


def run_query(
    con: duckdb.DuckDBPyConnection, design: str, ts: datetime | str | None, sql: str, **fmt: str
) -> list[tuple[Any, ...]]:
    cur = con.cursor()
    try:
        if design == "redirect" and ts is not None:
            cur.execute(f"SET VARIABLE {VAR} = {ts_literal(ts)}")
        try:
            return cur.execute(sql.format(t=relation(design, ts), **fmt)).fetchall()
        finally:
            if design == "redirect" and ts is not None:
                cur.execute(f"RESET VARIABLE {VAR}")
    finally:
        cur.close()


def as_of_rows(
    con: duckdb.DuckDBPyConnection, design: str, ts: datetime | str | None
) -> list[tuple[Any, ...]]:
    """Every column; ``pulled_at`` as epoch microseconds so results compare without a time zone library."""
    return run_query(
        con, design, ts, "SELECT * REPLACE (epoch_us(pulled_at) AS pulled_at) FROM {t} ORDER BY ALL"
    )


# ---------------------------------------------------------------- independent oracle


def oracle(
    scopes: Iterable[tuple[Any, ...]], rows: Iterable[tuple[Any, ...]], ts: int | None
) -> list[tuple[Any, ...]]:
    """V-02 ``replace_scope`` in plain Python (same rule as ``tests/gates/test_replacement.py``).

    ``scopes``: (pull_id, account_id, source_date, source_revision, pulled_at, complete);
    ``rows``: core-shaped tuples in ``CORE_COLUMNS`` order. ``pulled_at`` and ``ts`` are epoch microseconds.
    """
    winner: dict[tuple[Any, Any], tuple[int, int, str]] = {}
    for pull_id, account_id, source_date, rev, pulled_at, complete in scopes:
        if not complete or (ts is not None and pulled_at > ts):
            continue
        key = (account_id, source_date)
        prec = (rev, pulled_at, pull_id)
        if key not in winner or prec > winner[key]:
            winner[key] = prec
    keep = {(k[0], k[1], p[2]) for k, p in winner.items()}
    return sorted(r for r in rows if (r[0], r[1], r[7]) in keep)


# ---------------------------------------------------------------- measurements


def as_of_points(con: duckdb.DuckDBPyConnection) -> dict[str, datetime]:
    row = con.execute("SELECT max(pulled_at) AT TIME ZONE 'UTC' FROM meta.pull_scopes").fetchone()
    assert row is not None
    last: datetime = row[0]
    return {"now": last, "minus_15d": last - timedelta(days=15), "minus_365d": last - timedelta(days=365)}


def date_params(con: duckdb.DuckDBPyConnection) -> dict[str, str]:
    row = con.execute("SELECT max(source_date) FROM core.ad_daily").fetchone()
    assert row is not None
    end = row[0]
    return {"d90": f"DATE '{end - timedelta(days=120)}'", "d1": f"DATE '{end - timedelta(days=30)}'"}


def fetch_all(con: duckdb.DuckDBPyConnection, sql: str) -> list[tuple[Any, ...]]:
    return con.execute(sql).fetchall()


def timed(fn: Callable[[], object], runs: int) -> float:
    fn()  # warm-up
    samples = []
    for _ in range(runs):
        t0 = time.perf_counter()
        fn()
        samples.append(time.perf_counter() - t0)
    return statistics.median(samples)


def time_designs(con: duckdb.DuckDBPyConnection, designs: Iterable[str], runs: int) -> dict[str, Any]:
    """Median query time of every agent query per design and as_of, and its ratio to plain ``core``."""
    fmt = date_params(con)
    points = as_of_points(con)
    out: dict[str, Any] = {}
    for qname, sql in QUERIES.items():
        base = timed(partial(run_query, con, "core", None, sql, **fmt), runs)
        entry: dict[str, Any] = {"core_s": round(base, 4)}
        for design in designs:
            for pname, ts in points.items():
                s = timed(partial(run_query, con, design, ts, sql, **fmt), runs)
                entry[f"{design}@{pname}"] = {"s": round(s, 4), "ratio": round(s / base, 2)}
        out[qname] = entry
    return out


def scan_rows(con: duckdb.DuckDBPyConnection, sql: str) -> int:
    """Rows the table scans read after zone-map pruning (``EXPLAIN ANALYZE`` JSON profiling, writer side)."""
    con.execute("SET explain_output = 'all'")
    con.execute("PRAGMA enable_profiling = 'json'")
    con.execute("SET profiling_mode = 'detailed'")
    try:
        plan = con.execute("EXPLAIN ANALYZE " + sql).fetchall()
    finally:
        con.execute("PRAGMA disable_profiling")
    tree = json.loads(plan[0][1])

    def walk(node: dict[str, Any]) -> int:
        own = int(node.get("rows_scanned", 0)) if node.get("type") == "TABLE_SCAN" else 0
        return own + sum(walk(c) for c in node.get("children", []))

    return sum(walk(n) for n in tree["operator"])


# ---------------------------------------------------------------- DuckLake prototype (needs the extension)


def ducklake_replay(
    con: duckdb.DuckDBPyConnection, work: Path, runs: int, fmt: dict[str, str], points: dict[str, datetime]
) -> dict[str, Any]:
    """Replay the pulls into DuckLake (one snapshot per pull); read past state with ``AT (VERSION => n)``."""
    con.execute("INSTALL ducklake")
    con.execute("LOAD ducklake")
    con.execute(
        f"ATTACH {sql_str('ducklake:' + str(work / 'lake.ducklake'))} AS dl "
        f"(DATA_PATH {sql_str(work / 'dl')})"
    )
    con.execute(f"CREATE TABLE dl.ad_daily AS SELECT {CORE_COLUMNS} FROM core.ad_daily LIMIT 0")
    con.execute("CREATE TEMP TABLE snap (pulled_at TIMESTAMPTZ, snapshot_id BIGINT)")
    # Every complete pull in pulled_at order: close the scopes whose visible version it supersedes (also
    # when it wins with an empty scope), then insert the versions it makes visible.
    pulls = con.execute(
        "SELECT DISTINCT pull_id, account_id, epoch_us(pulled_at) AS us FROM meta.pull_scopes "
        "WHERE complete ORDER BY us, pull_id"
    ).fetchall()
    t0 = time.perf_counter()
    for pull_id, account_id, pulled_at in pulls:
        con.execute("BEGIN")
        con.execute(
            "DELETE FROM dl.ad_daily WHERE (account_id, source_date) IN "
            "(SELECT account_id, source_date FROM hist.ad_daily_versions "
            " WHERE account_id = $1 AND valid_to = make_timestamptz($2))",
            [account_id, pulled_at],
        )
        con.execute(
            f"INSERT INTO dl.ad_daily SELECT {CORE_COLUMNS} FROM hist.ad_daily_versions "
            "WHERE pull_id = $1 AND valid_from IS NOT NULL",
            [pull_id],
        )
        con.execute("COMMIT")
        con.execute(
            "INSERT INTO snap SELECT make_timestamptz($1), max(snapshot_id) FROM dl.snapshots()", [pulled_at]
        )
    replay_s = time.perf_counter() - t0
    files = sum(1 for _ in (work / "dl").rglob("*.parquet"))

    def at(ts: datetime) -> str:
        row = con.execute(f"SELECT max(snapshot_id) FROM snap WHERE pulled_at <= {ts_literal(ts)}").fetchone()
        return f"dl.ad_daily AT (VERSION => {row[0]})" if row and row[0] is not None else ""

    # A point before the first replayed pull has no snapshot; DuckLake cannot answer it.
    points = {k: v for k, v in points.items() if at(v)}

    timings: dict[str, Any] = {}
    for qname, sql in QUERIES.items():
        base = timed(partial(fetch_all, con, sql.format(t="core.ad_daily", **fmt)), runs)
        entry: dict[str, Any] = {"core_s": round(base, 4)}
        for pname, ts in points.items():
            rel = at(ts)
            s = timed(partial(fetch_all, con, sql.format(t=rel, **fmt)), runs)
            entry[f"ducklake@{pname}"] = {"s": round(s, 4), "ratio": round(s / base, 2)}
        timings[qname] = entry
    # Correctness against the interval design for one point.
    ts = points["minus_15d"]
    cols = "* REPLACE (epoch_us(pulled_at) AS pulled_at)"
    dl_rows = con.execute(f"SELECT {cols} FROM {at(ts)} ORDER BY ALL").fetchall()
    ref = con.execute(f"SELECT {cols} FROM core_as_of.ad_daily({ts_literal(ts)}) ORDER BY ALL").fetchall()
    return {
        "snapshots": len(pulls),
        "replay_s": round(replay_s, 1),
        "parquet_files": files,
        "matches_macro_at_minus_15d": dl_rows == ref,
        "timings": timings,
    }


def load_test(work: Path, scale: int, runs: int, *, ducklake_days: int = 0) -> dict[str, Any]:
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)
    shape = shape_for(scale)
    writer = Writer(work, memory_limit="2GB", threads=4)
    t0 = time.perf_counter()
    counts = build_store(writer.con, shape)
    out: dict[str, Any] = {
        "duckdb": duckdb.__version__,
        "scale": scale,
        "shape": asdict(shape),
        "rows": counts,
    }
    out["build_s"] = round(time.perf_counter() - t0, 1)
    gen = writer.publish("copy_database")
    out["generation_bytes"] = gen.gen_bytes
    lake = work / "lake"
    lake.mkdir()
    (work / "tmp").mkdir()
    worker = open_worker(gen.path, lake, work / "tmp")
    points = as_of_points(worker)
    out["as_of_points"] = {k: v.isoformat() for k, v in points.items()}
    out["agree"] = {
        p: as_of_rows(worker, "macro", ts)
        == as_of_rows(worker, "redirect", ts)
        == as_of_rows(worker, "resolve", ts)
        for p, ts in points.items()
    }
    out["now_equals_core"] = as_of_rows(worker, "macro", points["now"]) == as_of_rows(worker, "core", None)
    out["timings"] = time_designs(worker, ("resolve", "macro", "redirect"), runs)
    sql = "SELECT sum(spend) FROM {t}"
    out["rows_scanned"] = {
        "core": scan_rows(writer.con, sql.format(t=relation("core", None))),
        **{p: scan_rows(writer.con, sql.format(t=relation("macro", ts))) for p, ts in points.items()},
    }
    worker.close()
    print(json.dumps(out, default=str), file=sys.stderr, flush=True)
    if ducklake_days:
        dl_work = work / "ducklake"
        dl_work.mkdir()
        con = duckdb.connect(
            str(dl_work / "store.duckdb"), config={"extension_directory": str(dl_work / "ext")}
        )
        build_store(con, Shape(days=ducklake_days, campaigns=shape.campaigns))
        out["ducklake"] = {
            "days": ducklake_days,
            **ducklake_replay(con, dl_work, runs, date_params(con), as_of_points(con)),
        }
        con.close()
    writer.close()
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m spikes.sp07")
    sub = ap.add_subparsers(dest="cmd", required=True)
    lt = sub.add_parser("load", help="SP-07 as-of comparison")
    lt.add_argument("--work", required=True, help="scratch directory (deleted and recreated)")
    lt.add_argument("--scale", type=int, default=10)
    lt.add_argument("--runs", type=int, default=7)
    lt.add_argument(
        "--ducklake-days", type=int, default=0, help="also replay N days into DuckLake (downloads it)"
    )
    lt.add_argument("--keep", action="store_true", help="keep the scratch directory")
    args = ap.parse_args(argv)
    work = Path(args.work)
    try:
        result = load_test(work, args.scale, args.runs, ducklake_days=args.ducklake_days)
        print(json.dumps(result, indent=2, default=str))
    finally:
        if not args.keep:
            shutil.rmtree(work, ignore_errors=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
