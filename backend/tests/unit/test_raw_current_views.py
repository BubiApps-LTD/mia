# SPDX-License-Identifier: AGPL-3.0-only

"""``raw.<source>__<stream>__current`` applies the stream's declared replacement rule (P14.18, V-02).

``raw.<source>__<stream>`` stays the audit trail with every published pull's rows (U-04); its ``__current``
view keeps one row per source key, so an agent never deduplicates superseded pulls by hand:

- ``replace_scope`` by object (Google Play report files): per object the newest generation's lines only; an
  empty newer generation leaves the object with no line.
- ``replace_scope`` by account day: per day the newest pull whose window covers it; an empty pull blanks it.
- ``keyed_upsert``: the newest pull's row per key; a key missing from a newer pull keeps its older row.
- ``replace_scope`` by account (a snapshot): the newest pull's rows only.

``core.store_installs_daily`` builds its Google Play rows from the same ``__current`` view, so the model and
the view cannot drift (equivalence).
"""

import json
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import duckdb
import pyarrow as pa

from mia.connectors.google_play.bucket import BUCKET_SCHEMA
from mia.lake import LakeWriter, PullMeta
from mia.lake.manifest import PullRecord
from mia.state.projects import ProjectSnapshot
from mia.warehouse import load_models
from mia.warehouse.graph import models_dir
from mia.warehouse.raw import attach_lake, declared_raw_schemas
from tests._versions_oracle import rebuild_checked as rebuild_warehouse

D1, D2, D3 = date(2026, 11, 1), date(2026, 11, 2), date(2026, 11, 3)
DEV = "5173350473622005701"
OBJ_A = "stats/installs/installs_pkg.a_202611_country.csv"
OBJ_B = "stats/installs/installs_pkg.b_202611_country.csv"


class Clock:
    def __init__(self) -> None:
        self.now = datetime(2026, 12, 1, tzinfo=UTC)

    def __call__(self) -> datetime:
        self.now += timedelta(hours=1)
        return self.now


def _play_line(obj: str, package: str, day: date, n: int, installs: int) -> dict[str, Any]:
    fields = {"Date": day.isoformat(), "Package Name": package, "Country": "US"}
    fields |= {"Daily User Installs": str(installs), "Install events": str(installs + 1)}
    return {
        "source_date": day,
        "source_tz": "UTC",
        "object_name": obj,
        "report_month": "2026-11",
        "package_name": package,
        "dimension": "country",
        "line_number": n,
        "fields_json": json.dumps(fields),
    }


def _play(writer: LakeWriter, obj: str, generation: int, lines: list[tuple[date, int]]) -> PullRecord:
    package = obj.split("_")[1]
    meta = PullMeta(
        "google_play",
        "stats_installs",
        DEV,
        D1,
        date(2026, 11, 30),
        source_revision=f"{obj}@{generation:020d}",
        store_app_ref=package,
    )
    rows = [_play_line(obj, package, d, i + 1, v) for i, (d, v) in enumerate(lines)]
    batches = [pa.RecordBatch.from_pylist(rows, schema=BUCKET_SCHEMA)] if rows else []
    return writer.write_pull(meta, BUCKET_SCHEMA, batches)


def _views(lake: Path) -> duckdb.DuckDBPyConnection:
    conn = duckdb.connect()
    attach_lake(conn, lake)
    return conn


def test_play_object_current_view_keeps_only_the_newest_generation(tmp_path: Path) -> None:
    lake = tmp_path / "lake"
    writer = LakeWriter(lake, clock=Clock())
    _play(writer, OBJ_A, 1, [(D1, 10), (D2, 11), (D3, 12)])
    g2 = _play(writer, OBJ_A, 2, [(D1, 10), (D2, 99)])  # changes D2's value and drops the D3 line
    b1 = _play(writer, OBJ_B, 7, [(D1, 5)])
    conn = _views(lake)

    raw = conn.execute(
        "SELECT object_name, source_date, json_extract_string(fields_json, '$.\"Daily User Installs\"')"
        " FROM raw.google_play__stats_installs ORDER BY ALL"
    ).fetchall()
    assert len(raw) == 6  # the audit trail keeps both generations of OBJ_A

    current = conn.execute(
        "SELECT object_name, source_date, json_extract_string(fields_json, '$.\"Daily User Installs\"'),"
        " pull_id, store_item_ref FROM raw.google_play__stats_installs__current ORDER BY ALL"
    ).fetchall()
    assert current == [
        (OBJ_A, D1, "10", g2.pull_id, "pkg.a"),
        (OBJ_A, D2, "99", g2.pull_id, "pkg.a"),
        (OBJ_B, D1, "5", b1.pull_id, "pkg.b"),
    ]


def test_an_empty_newer_generation_blanks_its_object(tmp_path: Path) -> None:
    lake = tmp_path / "lake"
    writer = LakeWriter(lake, clock=Clock())
    _play(writer, OBJ_A, 1, [(D1, 10)])
    _play(writer, OBJ_B, 1, [(D1, 5)])
    assert _play(writer, OBJ_A, 2, []).status == "empty"
    conn = _views(lake)

    objects = conn.execute(
        "SELECT DISTINCT object_name FROM raw.google_play__stats_installs__current"
    ).fetchall()
    assert objects == [(OBJ_B,)]


def test_an_older_generation_pulled_later_does_not_win(tmp_path: Path) -> None:
    lake = tmp_path / "lake"
    writer = LakeWriter(lake, clock=Clock())
    g9 = _play(writer, OBJ_A, 9, [(D1, 90)])
    _play(writer, OBJ_A, 3, [(D1, 30)])  # a late download of an older generation
    conn = _views(lake)

    rows = conn.execute("SELECT pull_id FROM raw.google_play__stats_installs__current").fetchall()
    assert rows == [(g9.pull_id,)]


def _fx(writer: LakeWriter, window: tuple[date, date], rates: list[tuple[date, str, str]]) -> PullRecord:
    schema = declared_raw_schemas()["ecb_fx__daily_rates"]
    rows = [
        {"source_date": d, "source_tz": "CET", "base": "EUR", "quote": q, "rate": Decimal(r)}
        for d, q, r in rates
    ]
    meta = PullMeta("ecb_fx", "daily_rates", "ecb", window[0], window[1])
    return writer.write_pull(meta, schema, [pa.RecordBatch.from_pylist(rows, schema=schema)] if rows else [])


def test_account_day_current_view_takes_the_newest_pull_per_day_and_an_empty_pull_blanks_it(
    tmp_path: Path,
) -> None:
    lake = tmp_path / "lake"
    writer = LakeWriter(lake, clock=Clock())
    _fx(writer, (D1, D3), [(D1, "USD", "1.1"), (D2, "USD", "1.2"), (D3, "USD", "1.3")])
    p2 = _fx(writer, (D2, D2), [(D2, "USD", "1.25")])  # restates D2
    assert _fx(writer, (D3, D3), []).status == "empty"  # D3 restated to nothing
    conn = _views(lake)

    assert len(conn.execute("SELECT * FROM raw.ecb_fx__daily_rates").fetchall()) == 4
    current = conn.execute(
        "SELECT source_date, quote, rate, pull_id = ? FROM raw.ecb_fx__daily_rates__current ORDER BY ALL",
        [p2.pull_id],
    ).fetchall()
    assert current == [(D1, "USD", Decimal("1.1"), False), (D2, "USD", Decimal("1.25"), True)]


def _voided(writer: LakeWriter, orders: list[tuple[str, int]]) -> PullRecord:
    schema = declared_raw_schemas()["google_play__voided_purchases"]
    at = datetime(2026, 11, 1, tzinfo=UTC)
    rows = [
        {
            "source_date": D1,
            "source_tz": "UTC",
            "package_name": "pkg.a",
            "order_id": order,
            "voided_time": at,
            "voided_reason": reason,
        }
        for order, reason in orders
    ]
    meta = PullMeta("google_play", "voided_purchases", DEV, D1, D1, store_app_ref="pkg.a")
    return writer.write_pull(meta, schema, [pa.RecordBatch.from_pylist(rows, schema=schema)])


def test_keyed_upsert_current_view_keeps_the_newest_row_per_key(tmp_path: Path) -> None:
    lake = tmp_path / "lake"
    writer = LakeWriter(lake, clock=Clock())
    _voided(writer, [("GPA.1", 1), ("GPA.2", 2)])
    _voided(writer, [("GPA.1", 7)])  # a newer row for GPA.1; GPA.2 is absent and keeps its row
    conn = _views(lake)

    assert len(conn.execute("SELECT * FROM raw.google_play__voided_purchases").fetchall()) == 3
    current = conn.execute(
        "SELECT order_id, voided_reason FROM raw.google_play__voided_purchases__current ORDER BY ALL"
    ).fetchall()
    assert current == [("GPA.1", 7), ("GPA.2", 2)]


def test_snapshot_current_view_keeps_the_newest_pull_per_account(tmp_path: Path) -> None:
    lake = tmp_path / "lake"
    writer = LakeWriter(lake, clock=Clock())
    schema = declared_raw_schemas()["revenuecat__customers"]
    for ids in (["c1", "c2"], ["c2", "c3"]):
        rows = [{"customer_id": c} for c in ids]
        meta = PullMeta("revenuecat", "customers", "proj1", D1, D1)
        writer.write_pull(meta, schema, [pa.RecordBatch.from_pylist(rows, schema=schema)])
    conn = _views(lake)

    current = conn.execute(
        "SELECT customer_id FROM raw.revenuecat__customers__current ORDER BY ALL"
    ).fetchall()
    assert current == [("c2",), ("c3",)]


def test_every_declared_stream_has_a_current_view_with_its_raw_columns(tmp_path: Path) -> None:
    conn = _views(tmp_path / "lake")  # an empty lake: every declared stream has its stand-in
    views = {
        r[0]
        for r in conn.execute("SELECT view_name FROM duckdb_views() WHERE schema_name = 'raw'").fetchall()
    }
    from mia.connectors.registry import raw_replacements

    declared = raw_replacements()
    assert "google_play__stats_installs" in declared
    for name in declared:
        assert f"{name}__current" in views, name
        raw_cols = [r[0] for r in conn.execute(f"DESCRIBE raw.{name}").fetchall()]
        cur_cols = [r[0] for r in conn.execute(f"DESCRIBE raw.{name}__current").fetchall()]
        assert cur_cols == raw_cols, name


def test_store_installs_daily_play_rows_equal_the_current_view(tmp_path: Path) -> None:
    lake = tmp_path / "lake"
    writer = LakeWriter(lake, clock=Clock())
    _play(writer, OBJ_A, 1, [(D1, 10), (D2, 11), (D3, 12)])
    _play(writer, OBJ_A, 2, [(D1, 10), (D2, 99)])
    _play(writer, OBJ_B, 7, [(D1, 5)])
    target = tmp_path / "mia.duckdb"
    rebuild_warehouse(lake, target, load_models(models_dir()), None, ProjectSnapshot())

    with duckdb.connect(str(target), read_only=True) as conn:
        model = conn.execute(
            "SELECT store_app_ref, source_date, first_time_installs, install_events, line_number, pull_id"
            " FROM core.store_installs_daily WHERE source = 'google_play' ORDER BY ALL"
        ).fetchall()
        view = conn.execute(
            "SELECT package_name, source_date,"
            " CAST(json_extract_string(fields_json, '$.\"Daily User Installs\"') AS BIGINT),"
            " CAST(json_extract_string(fields_json, '$.\"Install events\"') AS BIGINT), line_number, pull_id"
            " FROM raw.google_play__stats_installs__current WHERE dimension = 'country' ORDER BY ALL"
        ).fetchall()
    assert len(model) == 3
    assert model == view


def test_current_views_take_the_project_scope_rule_of_their_raw_view(tmp_path: Path) -> None:
    """The sandbox compiler filters ``__current`` exactly as its raw view (U-09): e.g. store rows by
    ``store_item_ref``, ad rows by campaign, other rows by account."""
    from mia.mcp.sandbox.compiler import Filter, rule_for

    conn = _views(tmp_path / "lake")
    names = [
        r[0]
        for r in conn.execute(
            "SELECT view_name FROM duckdb_views()"
            " WHERE schema_name = 'raw' AND suffix(view_name, '__current')"
        ).fetchall()
    ]

    def cols(view: str) -> list[str]:
        return [str(r[0]) for r in conn.execute(f"DESCRIBE raw.{view}").fetchall()]

    assert names
    for name in names:
        base = name.removesuffix("__current")
        assert rule_for(f"raw.{name}", cols(name)) == rule_for(f"raw.{base}", cols(base)), name
    assert (
        rule_for(
            "raw.google_play__stats_installs__current", cols("google_play__stats_installs__current")
        ).filter
        is Filter.STORE_APP
    )
