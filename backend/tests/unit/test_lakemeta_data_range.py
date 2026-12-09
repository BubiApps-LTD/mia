# SPDX-License-Identifier: AGPL-3.0-only

"""Regression test for P14.15: ``covered_through`` is the newest day of data a pull wrote, not its window.

A Google Play monthly file pulled on 2026-12-07 asks for the window 2026-12-01..2026-12-31 but holds rows up
to 2026-12-02; an empty pull covers no day. The lake writer records the ``source_date`` range of the rows it
wrote (``data_start``/``data_end``), ``meta.pulls`` publishes it, and ``sync_status`` reports
``covered_through`` = the newest ``data_end`` of complete pulls and ``requested_through`` = how far MIA asked.
"""

import json
import os
import stat
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any, cast

import duckdb
import pyarrow as pa
import pytest
from sqlalchemy import Engine

from mia.lake.manifest import MANIFEST_DIR
from mia.lake.writer import LakeWriter, PullMeta
from mia.mcp.reader import Caller, ReadService
from mia.mcp.sandbox.runner import Worker
from mia.state import open_state
from mia.state.connections import record_lake_account
from mia.state.generations import GenerationStore
from mia.state.projects import ProjectStore
from mia.warehouse.lakemeta import publish_lake_meta

PULLED = datetime(2026, 12, 7, 6, 0, tzinfo=UTC)
CALLER = Caller("tok", ("read",), ("prj-a",))
ACCOUNT = "dev-1"
FIELDS: "list[pa.Field[pa.DataType]]" = [
    pa.field("source_date", pa.date32()),
    pa.field("installs", pa.int64()),
]
SCHEMA = pa.schema(FIELDS)


@dataclass(frozen=True)
class _Result:
    columns: tuple[str, ...]
    rows: tuple[tuple[Any, ...], ...]


class DuckWorker:
    """A query worker over an in-memory warehouse that holds only ``meta.pulls``."""

    def __init__(self, conn: duckdb.DuckDBPyConnection) -> None:
        self.conn = conn

    def query(self, sql: str, **_: Any) -> _Result:
        cursor = self.conn.execute(sql)
        names = tuple(d[0] for d in cursor.description or ())
        return _Result(names, tuple(tuple(r) for r in cursor.fetchall()))


def _batch(days: list[date]) -> pa.RecordBatch:
    return pa.RecordBatch.from_pydict(
        {"source_date": days, "installs": list(range(len(days)))}, schema=SCHEMA
    )


def _write(lake: Path, stream: str, start: date, end: date, days: list[date]) -> None:
    writer = LakeWriter(lake, clock=lambda: PULLED)
    meta = PullMeta("google_play", stream, ACCOUNT, window_start=start, window_end=end)
    writer.write_pull(meta, SCHEMA, [_batch(days)] if days else [])


@pytest.fixture
def engine(tmp_path: Path) -> Iterator[Engine]:
    engine = open_state(tmp_path / "state.sqlite")
    projects = ProjectStore(engine)
    projects.create_project("Project A", project_id="prj-a")
    projects.add_connection(
        "conn-play", source="google_play", level="project", display_name="Play", owner_project_id="prj-a"
    )
    record_lake_account(engine, "conn-play", "google_play", ACCOUNT)
    store = GenerationStore(engine, clock=lambda: PULLED)
    store.record_and_switch(store.next_number(), 1)
    try:
        yield engine
    finally:
        engine.dispose()


def _published(lake: Path) -> duckdb.DuckDBPyConnection:
    conn = duckdb.connect()
    publish_lake_meta(conn, lake)
    return conn


def _status(engine: Engine, conn: duckdb.DuckDBPyConnection) -> dict[str, dict[str, Any]]:
    worker = cast("Worker", DuckWorker(conn))
    reader = ReadService(lambda: engine, lambda: worker, clock=lambda: PULLED)
    return {s["stream"]: s for s in reader.sync_status(CALLER, "prj-a")["streams"]}


def test_covered_through_is_the_newest_day_written_not_the_window_end(tmp_path: Path, engine: Engine) -> None:
    lake = tmp_path / "lake"
    _write(
        lake, "stats_installs", date(2026, 12, 1), date(2026, 12, 31), [date(2026, 12, 1), date(2026, 12, 2)]
    )
    conn = _published(lake)
    assert conn.execute("SELECT data_start, data_end FROM meta.pulls").fetchall() == [
        (date(2026, 12, 1), date(2026, 12, 2))
    ]
    row = _status(engine, conn)["stats_installs"]
    assert row["covered_through"] == "2026-12-02"
    assert row["requested_through"] == "2026-12-07"  # the window end is capped at the day of the pull


def test_an_empty_pull_covers_no_day(tmp_path: Path, engine: Engine) -> None:
    lake = tmp_path / "lake"
    _write(lake, "voided_purchases", date(2026, 11, 3), date(2026, 12, 3), [])
    conn = _published(lake)
    assert conn.execute("SELECT status, data_start, data_end FROM meta.pulls").fetchall() == [
        ("empty", None, None)
    ]
    row = _status(engine, conn)["voided_purchases"]
    assert row["covered_through"] is None
    assert row["requested_through"] == "2026-12-03"


def test_an_unchanged_pull_carries_the_range_of_its_same_as_record(tmp_path: Path, engine: Engine) -> None:
    lake = tmp_path / "lake"
    days = [date(2026, 11, 28), date(2026, 12, 2)]
    _write(lake, "stats_installs", date(2026, 11, 1), date(2026, 12, 31), days)
    _write(lake, "stats_installs", date(2026, 11, 1), date(2026, 12, 31), days)
    rows = (
        _published(lake)
        .execute("SELECT status, data_start, data_end FROM meta.pulls ORDER BY status DESC")
        .fetchall()
    )
    assert rows == [
        ("written", date(2026, 11, 28), date(2026, 12, 2)),
        ("unchanged", date(2026, 11, 28), date(2026, 12, 2)),
    ]


def test_a_record_written_before_the_range_existed_is_filled_from_its_files(tmp_path: Path) -> None:
    lake = tmp_path / "lake"
    days = [date(2026, 10, 30), date(2026, 11, 2)]
    _write(lake, "stats_installs", date(2026, 10, 1), date(2026, 11, 30), days)
    _write(lake, "stats_installs", date(2026, 10, 1), date(2026, 11, 30), days)  # unchanged
    _write(lake, "voided_purchases", date(2026, 10, 1), date(2026, 11, 30), [])
    for record in (lake / MANIFEST_DIR).rglob("*.json"):  # as an older writer left them: no range keys
        data = json.loads(record.read_text())
        data.pop("data_start", None)
        data.pop("data_end", None)
        os.chmod(record, stat.S_IRUSR | stat.S_IWUSR)
        record.write_text(json.dumps(data))
    rows = (
        _published(lake)
        .execute("SELECT stream, status, data_start, data_end FROM meta.pulls ORDER BY stream, status DESC")
        .fetchall()
    )
    assert rows == [
        ("stats_installs", "written", date(2026, 10, 30), date(2026, 11, 2)),
        ("stats_installs", "unchanged", date(2026, 10, 30), date(2026, 11, 2)),
        ("voided_purchases", "empty", None, None),
    ]
