# SPDX-License-Identifier: AGPL-3.0-only

"""Acceptance test for P0.16 (SP-07, V-02 ``as_of``, ADR-0026).

``sql_query(as_of => ts)`` must return what ``core`` would have been with only the complete pulls made up
to ``ts``. The load test (``python -m spikes.sp07 load``) produced the numbers in ADR-0026; this suite keeps
the decision from regressing:

- every design (query-time resolve, interval table macro, schema redirection) matches an independent
  Python oracle of the replacement rule at every pull instant, including truncated pulls, stale
  out-of-order downloads, disappearing rows and empty scopes; ``as_of`` at the newest pull equals ``core``;
- the chosen table macro runs in the locked READ_ONLY worker on a published generation;
- zone maps keep the interval macro's scan close to ``core`` (the query-time resolve reads every version),
  and its query time stays under 2x ``core``;
- schema redirection fails silently when the variable is missing, which is why it is not chosen.
"""

import statistics
import time
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import duckdb
import pytest

from spikes.sp01 import Writer, open_worker
from spikes.sp07 import (
    CORE_COLUMNS,
    QUERIES,
    Shape,
    as_of_points,
    as_of_rows,
    build_store,
    date_params,
    oracle,
    relation,
    run_query,
    scan_rows,
)

TINY = Shape(accounts=3, days=60, campaigns=2, countries=3, window=7)
EPOCH = datetime(1970, 1, 1, tzinfo=UTC).replace(tzinfo=None)  # naive UTC, as the harness expects


def from_us(us: int) -> datetime:
    return EPOCH + timedelta(microseconds=us)


@pytest.fixture(scope="module")
def tiny(tmp_path_factory: pytest.TempPathFactory) -> Iterator[tuple[Writer, duckdb.DuckDBPyConnection]]:
    work = tmp_path_factory.mktemp("sp07-tiny")
    writer = Writer(work, memory_limit="512MB", threads=2)
    build_store(writer.con, TINY)
    gen = writer.publish("copy_database")
    (work / "lake").mkdir()
    (work / "tmp").mkdir()
    worker = open_worker(gen.path, work / "lake", work / "tmp")
    yield writer, worker
    worker.close()
    writer.close()


@pytest.fixture(scope="module")
def demo(tmp_path_factory: pytest.TempPathFactory) -> Iterator[tuple[Writer, duckdb.DuckDBPyConnection]]:
    work = tmp_path_factory.mktemp("sp07-demo")
    writer = Writer(work, memory_limit="1GB", threads=4)
    build_store(writer.con, Shape())
    gen = writer.publish("copy_database")
    (work / "lake").mkdir()
    (work / "tmp").mkdir()
    worker = open_worker(gen.path, work / "lake", work / "tmp")
    yield writer, worker
    worker.close()
    writer.close()


def fetch(con: duckdb.DuckDBPyConnection, sql: str) -> list[tuple[Any, ...]]:
    return con.execute(sql).fetchall()


def oracle_input(con: duckdb.DuckDBPyConnection) -> tuple[list[Any], list[Any]]:
    scopes = fetch(
        con,
        "SELECT pull_id, account_id, source_date, source_revision, epoch_us(pulled_at), complete "
        "FROM meta.pull_scopes",
    )
    cols = CORE_COLUMNS.replace("pulled_at", "epoch_us(pulled_at)")
    rows = fetch(con, f"SELECT {cols} FROM hist.ad_daily_versions")
    return scopes, rows


def test_fixture_has_every_v02_hazard(tiny: tuple[Writer, duckdb.DuckDBPyConnection]) -> None:
    _, con = tiny
    truncated = fetch(con, "SELECT count(*) FROM meta.pull_scopes WHERE NOT complete")[0][0]
    stale = fetch(
        con,
        "SELECT count(DISTINCT pull_id) FROM hist.ad_daily_versions h WHERE valid_from IS NULL AND EXISTS "
        "(SELECT 1 FROM meta.pull_scopes s WHERE s.account_id = h.account_id "
        "AND s.source_date = h.source_date AND s.complete AND s.pulled_at < h.pulled_at "
        "AND s.source_revision > h.source_revision)",
    )[0][0]
    empty = fetch(
        con,
        "SELECT count(*) FROM (SELECT account_id, source_date FROM meta.pull_scopes WHERE complete "
        "EXCEPT SELECT account_id, source_date FROM core.ad_daily)",
    )[0][0]
    retracted = fetch(
        con,
        "SELECT count(*) FROM (SELECT account_id, source_date, campaign_id, country "
        "FROM hist.ad_daily_versions "
        "EXCEPT SELECT account_id, source_date, campaign_id, country FROM core.ad_daily)",
    )[0][0]
    assert truncated > 0
    assert stale > 0
    assert empty > 0
    assert retracted > 0


@pytest.mark.parametrize("design", ["resolve", "macro", "redirect"])
def test_design_matches_oracle_at_every_pull_instant(
    tiny: tuple[Writer, duckdb.DuckDBPyConnection], design: str
) -> None:
    _, con = tiny
    scopes, rows = oracle_input(con)
    instants = sorted({s[4] for s in scopes})
    checks = [instants[0] - 1, *instants, *(i - 1 for i in instants[1::5]), instants[-1] + 10**12]
    for us in checks:
        expected = oracle(scopes, rows, us)
        got = as_of_rows(con, design, from_us(us))
        assert got == expected, f"{design} differs from the oracle at {from_us(us)}"


def test_as_of_newest_pull_equals_core_and_before_first_pull_is_empty(
    tiny: tuple[Writer, duckdb.DuckDBPyConnection],
) -> None:
    _, con = tiny
    now = as_of_points(con)["now"]
    assert as_of_rows(con, "macro", now) == as_of_rows(con, "core", None)
    first = fetch(con, "SELECT min(pulled_at) AT TIME ZONE 'UTC' FROM meta.pull_scopes")[0][0]
    assert as_of_rows(con, "macro", first - timedelta(microseconds=1)) == []


def test_truncated_pulls_never_reach_hist_and_stale_versions_get_no_interval(
    tiny: tuple[Writer, duckdb.DuckDBPyConnection],
) -> None:
    _, con = tiny
    leaked = fetch(
        con,
        "SELECT count(*) FROM hist.ad_daily_versions h JOIN meta.pull_scopes s "
        "USING (pull_id, account_id, source_date) WHERE NOT s.complete",
    )[0][0]
    assert leaked == 0
    bad = fetch(
        con,
        "SELECT count(*) FROM hist.ad_daily_versions WHERE valid_from IS NOT NULL AND "
        "(valid_to <= valid_from OR valid_from <> pulled_at)",
    )[0][0]
    assert bad == 0


def test_macro_runs_in_locked_read_only_worker(tiny: tuple[Writer, duckdb.DuckDBPyConnection]) -> None:
    _, con = tiny
    assert fetch(con, "SELECT current_setting('lock_configuration')")[0][0] is True
    ts = as_of_points(con)["minus_15d"]
    assert run_query(con, "macro", ts, "SELECT count(*) FROM {t}")[0][0] > 0
    with pytest.raises(duckdb.Error):
        con.execute("CREATE MACRO core_as_of.evil(x) AS TABLE SELECT 1")
    with pytest.raises(duckdb.Error):
        con.execute("LOAD ducklake")  # DuckLake would have to be bundled: autoload/install are off and locked


def test_redirect_without_variable_returns_nothing_silently(
    tiny: tuple[Writer, duckdb.DuckDBPyConnection],
) -> None:
    _, con = tiny
    ts = as_of_points(con)["minus_15d"]
    assert run_query(con, "redirect", ts, "SELECT count(*) FROM {t}")[0][0] > 0
    # run_query resets the variable; a query routed to the shadow schema without it is empty, not an error.
    assert fetch(con, f"SELECT count(*) FROM {relation('redirect', ts)}")[0][0] == 0


def test_interval_macro_scans_close_to_core_and_resolve_scans_all_versions(
    demo: tuple[Writer, duckdb.DuckDBPyConnection],
) -> None:
    writer, worker = demo
    points = as_of_points(worker)
    sql = "SELECT sum(spend) FROM {t}"
    core = scan_rows(writer.con, sql.format(t=relation("core", None)))
    versions = fetch(writer.con, "SELECT count(*) FROM hist.ad_daily_versions")[0][0]
    assert versions > 5 * core
    for name in ("now", "minus_15d"):
        assert scan_rows(writer.con, sql.format(t=relation("macro", points[name]))) <= 1.5 * core
    assert scan_rows(writer.con, sql.format(t=relation("resolve", points["now"]))) >= versions


def test_interval_macro_query_time_under_twice_core(demo: tuple[Writer, duckdb.DuckDBPyConnection]) -> None:
    _, con = demo
    fmt = date_params(con)
    ts = as_of_points(con)["minus_15d"]

    def total(design: str, at: datetime | None) -> float:
        t0 = time.perf_counter()
        for sql in QUERIES.values():
            run_query(con, design, at, sql, **fmt)
        return time.perf_counter() - t0

    total("core", None)  # warm-up
    # interleaved samples: a burst of host load hits both designs alike instead of one block of nine
    macro, core = [], []
    for _ in range(9):
        macro.append(total("macro", ts))
        core.append(total("core", None))
    assert statistics.median(macro) < 2 * statistics.median(core)


def test_store_is_built_from_hist_alone(demo: tuple[Writer, duckdb.DuckDBPyConnection]) -> None:
    """Rebuildability (U-04/T-04): ``core`` is exactly the versions whose interval is still open."""
    writer, _ = demo
    diff = fetch(
        writer.con,
        f"SELECT count(*) FROM ((SELECT {CORE_COLUMNS} FROM hist.ad_daily_versions "
        "WHERE valid_to = 'infinity') "
        f"EXCEPT ALL (SELECT {CORE_COLUMNS} FROM core.ad_daily))",
    )[0][0]
    assert diff == 0
    assert (
        fetch(writer.con, "SELECT count(*) FROM hist.ad_daily_versions WHERE valid_to = 'infinity'")[0][0]
        == (fetch(writer.con, "SELECT count(*) FROM core.ad_daily")[0][0])
    )
