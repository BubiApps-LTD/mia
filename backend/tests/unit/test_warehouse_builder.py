# SPDX-License-Identifier: AGPL-3.0-only

"""Acceptance test for P1.06: the warehouse builder (T-04, U-04).

The model graph is read from ``warehouse/sql`` (headers, inputs, topological order; cycles and
nondeterministic functions rejected). An incremental run recomputes only the changed partitions of a
partition-local model, from all of its input rows, rebuilds other affected models in full and leaves the
rest alone; its result equals a build from scratch for any split of the raw data. A failing run changes
nothing. ``attach_lake`` exposes only published pulls as ``raw`` views and ``mia rebuild-warehouse``
builds ``mia.duckdb`` from the lake.
"""

import itertools
import subprocess
import sys
import time
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import duckdb
import pyarrow as pa
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from mia import cli
from mia.lake import LakeWriter, PullMeta
from mia.warehouse import (
    ALL,
    GraphError,
    WarehouseBuilder,
    WarehouseBusyError,
    attach_lake,
    build_graph,
    load_models,
    parse_model,
    rebuild_warehouse,
)
from mia.warehouse.graph import models_dir

VERSIONS = """-- grain: one row per pulled version of a campaign day
-- keys: source_date, key, source_revision, value
-- partition: source_date
SELECT DISTINCT source_date, key, source_revision, value FROM raw.ads__days
"""
DAYS = """-- grain: one row per campaign day
-- keys: source_date, key
-- partition: source_date
SELECT source_date, key, value
FROM hist.day_versions
QUALIFY row_number() OVER (PARTITION BY source_date, key ORDER BY source_revision DESC, value DESC) = 1
"""
KEYS = """-- grain: one row per campaign key
-- keys: key
SELECT DISTINCT key FROM core.days
"""


def graph(**extra: str) -> WarehouseBuilder:
    models = [
        parse_model("hist.day_versions", VERSIONS),
        parse_model("core.days", DAYS),
        parse_model("link.keys", KEYS),
        *(parse_model(name.replace("__", "."), sql) for name, sql in extra.items()),
    ]
    return WarehouseBuilder(build_graph(models))


def raw_db() -> duckdb.DuckDBPyConnection:
    conn = duckdb.connect(":memory:")
    conn.execute("CREATE SCHEMA raw")
    conn.execute(
        "CREATE TABLE raw.ads__days (source_date DATE, key VARCHAR, source_revision INT, value VARCHAR)"
    )
    return conn


Row = tuple[date, str, int, str]


def insert(conn: duckdb.DuckDBPyConnection, rows: list[Row]) -> None:
    if rows:
        conn.executemany("INSERT INTO raw.ads__days VALUES (?, ?, ?, ?)", rows)


def table(conn: duckdb.DuckDBPyConnection, name: str) -> set[tuple[object, ...]]:
    return set(conn.execute(f"SELECT * FROM {name}").fetchall())  # noqa: S608


D1, D2, D3 = date(2026, 10, 1), date(2026, 10, 2), date(2026, 10, 3)


# --- model graph -----------------------------------------------------------------------------------------


def test_graph_reads_headers_inputs_and_order() -> None:
    builder = graph()
    g = builder.graph
    assert g.order == ("hist.day_versions", "core.days", "link.keys")
    days = g.models["core.days"]
    assert (days.grain, days.keys, days.partition) == (
        "one row per campaign day",
        ("source_date", "key"),
        "source_date",
    )
    assert g.deps("core.days") == ("hist.day_versions",)
    assert g.externals("hist.day_versions") == ("raw.ads__days",)
    assert g.models["link.keys"].partition is None
    assert g.downstream(["core.days"]) == {"core.days", "link.keys"}


def test_references_in_comments_and_strings_are_not_inputs() -> None:
    model = parse_model(
        "core.x",
        "-- grain: g\n-- keys: a\n-- reads core.never\n"
        "SELECT 'raw.fake' AS a /* hist.nope */ FROM raw.s__t\n",
    )
    assert model.inputs == {"raw.s__t"}


@pytest.mark.parametrize(
    ("name", "sql", "reason"),
    [
        ("core.x", "SELECT 1 AS a", "grain"),
        ("core.x", "-- grain: g\nSELECT 1 AS a", "keys"),
        ("core.x", "-- grain: g\n-- keys: a\n-- partition: b\nSELECT 1 AS a, 2 AS b", "partition"),
        ("core.x", "-- grain: g\n-- keys: a\nSELECT now() AS a", "nondeterministic"),
        ("core.x", "-- grain: g\n-- keys: a\nSELECT current_timestamp AS a", "nondeterministic"),
        ("core.x", "-- grain: g\n-- keys: a\nSELECT RANDOM () AS a", "nondeterministic"),
        ("core.x", "-- grain: g\n-- keys: a\nSELECT gen_random_uuid() AS a", "nondeterministic"),
        ("core.x", "-- grain: g\n-- keys: a\nSELECT a FROM core.x", "own table"),
        ("raw.x", "-- grain: g\n-- keys: a\nSELECT 1 AS a", "layer"),
        ("state.x", "-- grain: g\n-- keys: a\nSELECT 1 AS a", "layer"),
    ],
)
def test_invalid_models_are_rejected(name: str, sql: str, reason: str) -> None:
    with pytest.raises(GraphError, match=reason):
        parse_model(name, sql)


def test_cycles_and_duplicates_are_rejected() -> None:
    a = parse_model("core.a", "-- grain: g\n-- keys: k\nSELECT k FROM core.b")
    b = parse_model("core.b", "-- grain: g\n-- keys: k\nSELECT k FROM core.a")
    with pytest.raises(GraphError, match="cycle"):
        build_graph([a, b])
    with pytest.raises(GraphError, match="twice"):
        build_graph([a, a])


def test_models_load_from_a_folder(tmp_path: Path) -> None:
    root = tmp_path / "sql"
    (root / "core").mkdir(parents=True)
    (root / "hist").mkdir()
    (root / "core" / "days.sql").write_text(DAYS)
    (root / "hist" / "day_versions.sql").write_text(VERSIONS)
    g = load_models(root)
    assert g.order == ("hist.day_versions", "core.days")
    assert load_models(tmp_path / "missing").order == ()
    (root / "core" / "nested").mkdir()
    (root / "core" / "nested" / "x.sql").write_text(KEYS)
    with pytest.raises(GraphError, match=r"<layer>/<table>\.sql"):
        load_models(root)


def test_repository_models_form_a_valid_graph() -> None:
    assert models_dir().name in {"sql", "_warehouse_sql"}
    load_models(models_dir())  # every model in warehouse/sql passes the T-04 checks


# --- builds and incremental runs -------------------------------------------------------------------------


def test_incremental_run_recomputes_only_changed_partitions() -> None:
    builder, conn = graph(), raw_db()
    insert(conn, [(D1, "c1", 1, "10"), (D2, "c1", 1, "20")])
    first = builder.build(conn)
    assert first.rebuilt == ("hist.day_versions", "core.days", "link.keys")

    # D1 changes behind the builder's back (not reported); D2 gets a restatement that is reported.
    insert(conn, [(D1, "c1", 9, "stale-check"), (D2, "c1", 2, "21"), (D2, "c2", 1, "5")])
    report = builder.run(conn, {"raw.ads__days": {D2}})

    assert report.partitions == {"hist.day_versions": (D2,), "core.days": (D2,)}
    assert report.rebuilt == ("link.keys",)  # not partition-local: rebuilt in full
    assert table(conn, "core.days") == {(D1, "c1", "10"), (D2, "c1", "21"), (D2, "c2", "5")}
    assert table(conn, "link.keys") == {("c1",), ("c2",)}


def test_a_run_without_changes_touches_nothing() -> None:
    builder, conn = graph(), raw_db()
    insert(conn, [(D1, "c1", 1, "10")])
    builder.build(conn)
    report = builder.run(conn, {})
    assert (report.rebuilt, dict(report.partitions)) == ((), {})
    report = builder.run(conn, {"raw.other": ALL, "raw.ads__days": set()})
    assert (report.rebuilt, dict(report.partitions)) == ((), {})


def test_a_full_change_rebuilds_the_whole_chain() -> None:
    builder, conn = graph(), raw_db()
    insert(conn, [(D1, "c1", 1, "10")])
    builder.build(conn)
    conn.execute("DELETE FROM raw.ads__days")
    insert(conn, [(D3, "c9", 1, "1")])
    report = builder.run(conn, {"raw.ads__days": ALL})
    assert report.rebuilt == ("hist.day_versions", "core.days", "link.keys")
    assert table(conn, "core.days") == {(D3, "c9", "1")}


rows_strategy = st.lists(
    st.tuples(
        st.sampled_from([D1, D2, D3]),
        st.sampled_from(["c1", "c2"]),
        st.integers(1, 4),
        st.sampled_from("abc"),
    ),
    max_size=12,
)


@settings(max_examples=40, deadline=None)
@given(rows=rows_strategy, cuts=st.lists(st.integers(0, 12), max_size=3))
def test_incremental_equals_full_for_any_split(rows: list[Row], cuts: list[int]) -> None:
    builder = graph()
    full = raw_db()
    insert(full, rows)
    builder.build(full)

    inc = raw_db()
    builder.build(inc)
    bounds = [0, *sorted(c for c in cuts if c <= len(rows)), len(rows)]
    for start, end in itertools.pairwise(bounds):
        batch = rows[start:end]
        insert(inc, batch)
        builder.run(inc, {"raw.ads__days": {r[0] for r in batch}})

    for name in builder.graph.order:
        assert table(inc, name) == table(full, name), name


def test_a_failing_run_changes_nothing() -> None:
    checked = """-- grain: one row per campaign day with a numeric value
-- keys: source_date, key
-- partition: source_date
SELECT source_date, key, CAST(value AS INTEGER) AS amount FROM core.days
"""
    builder, conn = graph(core__amounts=checked), raw_db()
    insert(conn, [(D1, "c1", 1, "10")])
    builder.build(conn)
    insert(conn, [(D1, "c1", 2, "not a number")])
    with pytest.raises(duckdb.ConversionException):
        builder.run(conn, {"raw.ads__days": {D1}})
    assert table(conn, "core.days") == {(D1, "c1", "10")}
    assert table(conn, "hist.day_versions") == {(D1, "c1", 1, "10")}


def test_models_wait_for_a_missing_input_and_are_created_later() -> None:
    builder = graph()
    conn = duckdb.connect(":memory:")
    report = builder.build(conn)
    assert report.waiting == ("hist.day_versions", "core.days", "link.keys")
    conn.execute("CREATE SCHEMA raw")
    conn.execute(
        "CREATE TABLE raw.ads__days (source_date DATE, key VARCHAR, source_revision INT, value VARCHAR)"
    )
    insert(conn, [(D1, "c1", 1, "10")])
    report = builder.run(conn, {"raw.ads__days": {D1}})
    assert report.rebuilt == ("hist.day_versions", "core.days", "link.keys")
    assert table(conn, "core.days") == {(D1, "c1", "10")}


def test_builds_add_no_build_metadata() -> None:
    builder = graph()
    a, b = raw_db(), raw_db()
    insert(a, [(D1, "c1", 1, "10")])
    insert(b, [(D1, "c1", 1, "10")])
    builder.build(a)
    time.sleep(0.01)
    builder.build(b)
    for name in builder.graph.order:
        assert table(a, name) == table(b, name)
    cols = {
        r[0]
        for r in a.execute(
            "SELECT column_name FROM duckdb_columns() WHERE NOT internal AND schema_name <> 'raw'"
        ).fetchall()
    }
    assert cols == {"source_date", "key", "source_revision", "value"}


# --- raw views over the lake and mia rebuild-warehouse ---------------------------------------------------

FIELDS: "list[pa.Field[pa.DataType]]" = [
    pa.field("source_date", pa.date32()),
    pa.field("key", pa.string()),
    pa.field("value", pa.string()),
]
SCHEMA = pa.schema(FIELDS)


class Clock:
    def __init__(self) -> None:
        self.now = datetime(2026, 10, 31, 12, 0, tzinfo=UTC)

    def __call__(self) -> datetime:
        self.now += timedelta(minutes=1)
        return self.now


def pull(
    writer: LakeWriter, rows: list[tuple[date, str, str]], revision: str, *, complete: bool = True
) -> None:
    meta = PullMeta("ads", "days", "acc1", D1, D3, source_revision=revision, complete=complete)
    data = pa.RecordBatch.from_pylist(
        [{"source_date": d, "key": k, "value": v} for d, k, v in rows], schema=SCHEMA
    )
    writer.write_pull(meta, SCHEMA, [data])


LAKE_MODEL = """-- grain: one row per campaign day, newest source revision
-- keys: source_date, key
-- partition: source_date
SELECT source_date, key, value
FROM raw.ads__days
QUALIFY row_number() OVER (PARTITION BY source_date, key ORDER BY source_revision DESC, pulled_at DESC) = 1
"""


def test_raw_views_hold_published_pulls_only(tmp_path: Path) -> None:
    lake = tmp_path / "lake"
    writer = LakeWriter(lake, clock=Clock())
    pull(writer, [(D1, "c1", "10")], "r1")
    pull(writer, [(D1, "c1", "10")], "r2")  # unchanged: no file, rows of the first pull
    pull(writer, [(D1, "c1", "99"), (D2, "c2", "1")], "r3", complete=False)  # truncated: never published
    conn = duckdb.connect(":memory:")
    assert attach_lake(conn, lake) == ("raw.ads__days",)
    assert conn.execute("SELECT source_date, key, value, source_revision FROM raw.ads__days").fetchall() == [
        (D1, "c1", "10", "r1")
    ]
    assert attach_lake(duckdb.connect(":memory:"), tmp_path / "empty") == ()


def test_a_failed_attach_leaves_the_previous_raw_layer(tmp_path: Path) -> None:
    """The raw layer is replaced as a whole: a view that cannot be made takes the others back with it."""
    lake = tmp_path / "lake"
    writer = LakeWriter(lake, clock=Clock())
    pull(writer, [(D1, "c1", "10")], "r1")
    conn = duckdb.connect(":memory:")
    attach_lake(conn, lake)
    views = "SELECT view_name, sql FROM duckdb_views() WHERE schema_name = 'raw' ORDER BY view_name"
    before = conn.execute(views).fetchall()
    pull(writer, [(D1, "c1", "11")], "r2")
    [path] = [p for p in lake.rglob("*.parquet") if p.as_posix() not in str(before)]
    content = path.read_bytes()
    path.unlink()  # lake files are read-only
    path.write_bytes(b"not parquet")
    with pytest.raises(duckdb.Error):
        attach_lake(conn, lake)
    assert conn.execute(views).fetchall() == before
    assert conn.execute("SELECT count(*) FROM raw.published_pulls").fetchall() == [(1,)]
    path.write_bytes(content)
    attach_lake(conn, lake)
    assert conn.execute("SELECT count(*) FROM raw.published_pulls").fetchall() == [(2,)]


def test_lake_maintenance_sees_a_rebuild_that_is_attaching_the_lake(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Nothing may be deleted while the raw views are being made: their files are not known yet (P11.30)."""
    from mia.warehouse import raw

    pull(LakeWriter(tmp_path / "lake", clock=Clock()), [(D1, "c1", "10")], "r1")
    building = raw.rebuild_tmp(tmp_path / "mia.duckdb")
    seen = set()
    create = raw._create_view

    def spy(*args: Any) -> None:
        create(*args)
        wal = building.with_name(building.name + ".wal").exists()
        seen.add((wal, raw.lake_files_in_use(tmp_path)))

    monkeypatch.setattr(raw, "_create_view", spy)
    rebuild_warehouse(tmp_path / "lake", tmp_path / "mia.duckdb", build_graph([]))
    assert seen == {(True, None)}
    assert raw.lake_files_in_use(tmp_path) is not None


def test_rebuild_warehouse_builds_from_the_lake(tmp_path: Path) -> None:
    lake, target, sql = tmp_path / "lake", tmp_path / "mia.duckdb", tmp_path / "sql"
    (sql / "core").mkdir(parents=True)
    (sql / "core" / "days.sql").write_text(LAKE_MODEL)
    writer = LakeWriter(lake, clock=Clock())
    pull(writer, [(D1, "c1", "10"), (D2, "c1", "20")], "r1")
    pull(writer, [(D1, "c1", "11")], "r2")

    target.write_bytes(b"not a duckdb file")  # a corrupt warehouse is what a rebuild replaces
    result = rebuild_warehouse(lake, target, load_models(sql))
    assert result.raw_views == ("raw.ads__days",)
    assert result.report.rebuilt == ("core.days",)
    with duckdb.connect(str(target), read_only=True) as conn:
        assert table(conn, "core.days") == {(D1, "c1", "11"), (D2, "c1", "20")}
    assert sorted(p.name for p in tmp_path.iterdir()) == ["lake", "mia.duckdb", "sql"]


def test_rebuild_refuses_while_the_writer_holds_the_warehouse(tmp_path: Path) -> None:
    target = tmp_path / "mia.duckdb"
    duckdb.connect(str(target)).close()
    holder = subprocess.Popen(  # noqa: S603 - fixed argv
        [
            sys.executable,
            "-c",
            "import duckdb, sys, time; c = duckdb.connect(sys.argv[1]); print('ok', flush=True); "
            "time.sleep(30)",
            str(target),
        ],
        stdout=subprocess.PIPE,
        text=True,
    )
    try:
        assert holder.stdout is not None
        assert holder.stdout.readline().strip() == "ok"
        with pytest.raises(WarehouseBusyError):
            rebuild_warehouse(tmp_path / "lake", target, build_graph([]))
    finally:
        holder.kill()
        holder.wait()


def test_cli_rebuild_warehouse(data_dir: Path, capsys: pytest.CaptureFixture[str]) -> None:
    writer = LakeWriter(data_dir / "lake", clock=Clock())
    pull(writer, [(D1, "c1", "10")], "r1")
    assert cli.main(["rebuild-warehouse", "--data-dir", str(data_dir)]) == 0
    out = capsys.readouterr().out
    assert "raw views: 1" in out
    with duckdb.connect(str(data_dir / "mia.duckdb"), read_only=True) as conn:
        assert conn.execute("SELECT count(*) FROM raw.ads__days").fetchone() == (1,)
