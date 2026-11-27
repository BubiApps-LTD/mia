# SPDX-License-Identifier: AGPL-3.0-only

"""Acceptance test for P1.04: the lake writer (V-01, V-08).

Arrow batches of one pull become ZSTD Parquet files in the hive layout of docs/architecture/overview.md
(``source=/stream=/account=/month=/pull=<pulled_at>-<uuid>.parquet``), one file per pull and month,
written tmp → rename and visible only once the pull manifest lists them. A complete pull whose content
equals the previous complete pull of the same window writes no file; the manifest records it as
``unchanged``.
"""

import json
import os
import stat
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import duckdb
import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from mia.lake import LakeWriteError, LakeWriter, PullMeta

FIELDS: "list[pa.Field[pa.DataType]]" = [
    pa.field("source_date", pa.date32()),
    pa.field("campaign_id", pa.string()),
    pa.field("impressions", pa.int64()),
]
SCHEMA = pa.schema(FIELDS)


def batch(*rows: tuple[date, str, int]) -> pa.RecordBatch:
    return pa.RecordBatch.from_pylist(
        [{"source_date": d, "campaign_id": c, "impressions": i} for d, c, i in rows], schema=SCHEMA
    )


class Clock:
    def __init__(self) -> None:
        self.now = datetime(2026, 10, 31, 12, 0, tzinfo=UTC)

    def __call__(self) -> datetime:
        self.now += timedelta(minutes=1)
        return self.now


@pytest.fixture
def lake(tmp_path: Path) -> Path:
    return tmp_path / "lake"


@pytest.fixture
def writer(lake: Path) -> LakeWriter:
    return LakeWriter(lake, clock=Clock())


META = PullMeta(
    source="meta_ads",
    stream="insights_daily",
    account_id="act_123",
    window_start=date(2026, 9, 29),
    window_end=date(2026, 10, 2),
    source_revision="r1",
    api_version="v24.0",
)
OCT = batch((date(2026, 10, 1), "c1", 10), (date(2026, 10, 2), "c1", 12))
SEP = batch((date(2026, 9, 29), "c1", 7), (date(2026, 9, 30), "c2", 3))


def parquet_files(lake: Path) -> list[Path]:
    return sorted(p for p in lake.rglob("*") if p.is_file() and p.suffix == ".parquet")


def test_hive_layout_one_file_per_pull_and_month_zstd(writer: LakeWriter, lake: Path) -> None:
    record = writer.write_pull(META, SCHEMA, [OCT, SEP])

    assert record.status == "written"
    assert record.rows == 4
    assert [f.month for f in record.files] == ["2026-09", "2026-10"]
    files = parquet_files(lake)
    assert len(files) == 2
    for f, month in zip(files, ("2026-09", "2026-10"), strict=True):
        rel = f.relative_to(lake).as_posix()
        stamp = record.pulled_at.strftime("%Y%m%dT%H%M%S%fZ")
        assert rel == (
            f"source=meta_ads/stream=insights_daily/account=act_123/month={month}/"
            f"pull={stamp}-{record.pull_id}.parquet"
        )
        meta = pq.ParquetFile(f).metadata
        assert meta.row_group(0).column(0).compression == "ZSTD"
        assert not os.stat(f).st_mode & (stat.S_IWUSR | stat.S_IWGRP | stat.S_IWOTH), "write-once (V-01)"


def test_rows_carry_provenance_and_read_back_with_duckdb(writer: LakeWriter, lake: Path) -> None:
    record = writer.write_pull(META, SCHEMA, [OCT, SEP])

    glob = f"{lake}/source=*/stream=*/account=*/month=*/*.parquet"
    rows = (
        duckdb.connect()
        .execute(
            "SELECT month, campaign_id, impressions, source, stream, account_id, pull_id, source_revision, "
            "epoch_us(pulled_at) FROM read_parquet(?, hive_partitioning = true) ORDER BY source_date",
            [glob],
        )
        .fetchall()
    )
    assert [(r[0], r[1], r[2]) for r in rows] == [
        ("2026-09", "c1", 7),
        ("2026-09", "c2", 3),
        ("2026-10", "c1", 10),
        ("2026-10", "c1", 12),
    ]
    assert {r[3:8] for r in rows} == {("meta_ads", "insights_daily", "act_123", record.pull_id, "r1")}
    assert {r[8] for r in rows} == {int(record.pulled_at.timestamp() * 1_000_000)}
    schema = pq.read_schema(record.files[0].absolute(lake))
    assert schema.field("pulled_at").type == pa.timestamp("us", tz="UTC")
    assert "project_id" not in schema.names


def test_manifest_lists_every_committed_file(writer: LakeWriter, lake: Path) -> None:
    record = writer.write_pull(META, SCHEMA, [OCT, SEP])

    [listed] = writer.pulls()
    assert listed == record
    assert listed.complete
    assert listed.api_version == "v24.0"
    assert listed.window_start == date(2026, 9, 29)
    assert listed.window_end == date(2026, 10, 2)
    assert sorted(writer.visible_files()) == parquet_files(lake)
    for f in record.files:
        assert f.rows == 2
        assert f.bytes == f.absolute(lake).stat().st_size
    entry = json.loads(next((lake / "_manifest").rglob("*.json")).read_text())
    assert entry["pull_id"] == record.pull_id
    assert entry["status"] == "written"


def test_unchanged_content_writes_no_file(writer: LakeWriter, lake: Path) -> None:
    first = writer.write_pull(META, SCHEMA, [OCT, SEP])
    second = writer.write_pull(META, SCHEMA, [OCT, SEP])
    third = writer.write_pull(META, SCHEMA, [OCT, SEP])

    assert second.status == "unchanged"
    assert second.files == ()
    assert second.same_as == first.pull_id
    assert third.same_as == first.pull_id
    assert second.content_hash == first.content_hash
    assert len(parquet_files(lake)) == 2
    assert [p.pull_id for p in writer.pulls()] == [first.pull_id, second.pull_id, third.pull_id]

    changed = writer.write_pull(META, SCHEMA, [OCT, batch((date(2026, 9, 29), "c1", 8))])
    assert changed.status == "written"
    assert changed.same_as is None
    assert len(parquet_files(lake)) == 4


def test_unchanged_is_per_window_and_never_against_incomplete_pulls(writer: LakeWriter) -> None:
    writer.write_pull(META, SCHEMA, [OCT])
    other_window = PullMeta(**{**META.__dict__, "window_start": date(2026, 10, 1)})
    assert writer.write_pull(other_window, SCHEMA, [OCT]).status == "written"
    other_account = PullMeta(**{**META.__dict__, "account_id": "act_999"})
    assert writer.write_pull(other_account, SCHEMA, [OCT]).status == "written"

    truncated = PullMeta(**{**META.__dict__, "complete": False})
    partial = writer.write_pull(truncated, SCHEMA, [OCT])
    assert partial.status == "written"
    assert not partial.complete
    after = writer.write_pull(META, SCHEMA, [OCT])
    assert after.status == "unchanged", "the last complete pull is the baseline, not the truncated one"


def test_empty_pull_is_an_explicit_record_without_a_file(writer: LakeWriter, lake: Path) -> None:
    record = writer.write_pull(META, SCHEMA, [])

    assert record.status == "empty"
    assert record.rows == 0
    assert record.files == ()
    assert parquet_files(lake) == []
    assert writer.pulls() == [record]
    assert writer.write_pull(META, SCHEMA, []).status == "unchanged"


def test_failed_pull_leaves_nothing_visible(writer: LakeWriter, lake: Path) -> None:
    def broken() -> Iterator[pa.RecordBatch]:
        yield OCT
        raise RuntimeError("connection reset")

    with pytest.raises(RuntimeError, match="connection reset"):
        writer.write_pull(META, SCHEMA, broken())

    assert [p for p in lake.rglob("*") if p.is_file()] == []
    assert writer.pulls() == []


def test_failed_manifest_commit_removes_the_renamed_files(
    writer: LakeWriter, lake: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail(*_: object) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(writer, "_commit_manifest", fail)
    with pytest.raises(OSError, match="disk full"):
        writer.write_pull(META, SCHEMA, [OCT, SEP])

    assert parquet_files(lake) == []
    assert writer.pulls() == []


def test_sweep_removes_crash_leftovers_but_never_committed_files(writer: LakeWriter, lake: Path) -> None:
    record = writer.write_pull(META, SCHEMA, [OCT])
    month = record.files[0].absolute(lake).parent
    orphan = month / "pull=20261031T000000000000Z-00000000-0000-0000-0000-000000000000.parquet"
    orphan.write_bytes(b"crash between rename and manifest")
    tmp = month / ".pull=x.parquet.tmp"
    tmp.write_bytes(b"crash during write")
    manifest_tmp = next((lake / "_manifest").rglob("*.json")).parent / ".pull=y.json.tmp"
    manifest_tmp.write_bytes(b"{")

    removed = writer.sweep()

    assert sorted(removed) == sorted([orphan, tmp, manifest_tmp])
    assert parquet_files(lake) == [record.files[0].absolute(lake)]
    assert writer.pulls() == [record]


def test_uncommitted_files_are_not_visible(writer: LakeWriter, lake: Path) -> None:
    record = writer.write_pull(META, SCHEMA, [OCT])
    orphan = record.files[0].absolute(lake).parent / "pull=20261031T000000000000Z-orphan.parquet"
    orphan.write_bytes(b"x")
    assert writer.visible_files() == [record.files[0].absolute(lake)]


def test_rows_without_source_date_use_the_pull_month(writer: LakeWriter, lake: Path) -> None:
    schema = pa.schema([("app_id", pa.string()), ("name", pa.string())])
    snapshot = pa.RecordBatch.from_pylist([{"app_id": "a1", "name": "App"}], schema=schema)
    record = writer.write_pull(PullMeta("app_store", "apps", "team 1/x"), schema, [snapshot])

    [f] = record.files
    assert f.month == record.pulled_at.strftime("%Y-%m")
    assert f.path.startswith("source=app_store/stream=apps/account=team%201%2Fx/month=")
    assert pq.read_table(f.absolute(lake)).column("source_revision").to_pylist() == [None]


def test_source_revision_column_from_the_source_is_kept(writer: LakeWriter, lake: Path) -> None:
    schema = SCHEMA.append(pa.field("source_revision", pa.string()))
    data = pa.RecordBatch.from_pylist(
        [{"source_date": date(2026, 10, 1), "campaign_id": "c1", "impressions": 1, "source_revision": "g7"}],
        schema=schema,
    )
    record = writer.write_pull(META, schema, [data])
    assert pq.read_table(record.files[0].absolute(lake)).column("source_revision").to_pylist() == ["g7"]


@pytest.mark.parametrize("column", ["project_id", "pull_id", "pulled_at", "source", "stream", "account_id"])
def test_reserved_columns_are_rejected(writer: LakeWriter, column: str) -> None:
    schema = SCHEMA.append(pa.field(column, pa.string()))
    with pytest.raises(LakeWriteError, match=column):
        writer.write_pull(META, schema, [])


def test_batches_must_match_the_declared_schema(writer: LakeWriter, lake: Path) -> None:
    other = pa.RecordBatch.from_pylist([{"x": 1}])
    with pytest.raises(LakeWriteError, match="schema"):
        writer.write_pull(META, SCHEMA, [OCT, other])
    assert [p for p in lake.rglob("*") if p.is_file()] == []


def test_null_source_date_is_rejected(writer: LakeWriter) -> None:
    bad = pa.RecordBatch.from_pylist(
        [{"source_date": None, "campaign_id": "c1", "impressions": 1}], schema=SCHEMA
    )
    with pytest.raises(LakeWriteError, match="source_date"):
        writer.write_pull(META, SCHEMA, [bad])


@pytest.mark.parametrize(
    ("field", "value"),
    [("source", "Meta-Ads"), ("stream", "../x"), ("account_id", ""), ("account_id", ".."), ("source", "")],
)
def test_unsafe_names_are_rejected(writer: LakeWriter, field: str, value: str) -> None:
    meta = PullMeta(**{**META.__dict__, field: value})
    with pytest.raises(LakeWriteError):
        writer.write_pull(meta, SCHEMA, [OCT])


def test_clock_must_be_utc(lake: Path) -> None:
    writer = LakeWriter(lake, clock=lambda: datetime(2026, 10, 31, 12, 0))  # noqa: DTZ001
    with pytest.raises(LakeWriteError, match="UTC"):
        writer.write_pull(META, SCHEMA, [OCT])


def test_lake_coverage_counts_the_windows_of_complete_pulls_per_connection(
    writer: LakeWriter, lake: Path
) -> None:
    """J-09/V-06: the gap scan's coverage is the windows of complete pulls (an empty pull covers its days, a
    truncated one does not); with accounts named, a day counts only when every account holds it."""
    from mia.lake.coverage import ConnectionLake, LakeCoverage

    writer.write_pull(META, SCHEMA, [OCT])  # act_123: 09-29 .. 10-02
    writer.write_pull(PullMeta(**{**META.__dict__, "window_start": date(2026, 10, 3),
                                  "window_end": date(2026, 10, 4)}), SCHEMA, [])  # fmt: skip
    truncated = {"window_start": date(2026, 10, 5), "window_end": date(2026, 10, 5), "complete": False}
    writer.write_pull(PullMeta(**{**META.__dict__, **truncated}), SCHEMA, [OCT])
    writer.write_pull(PullMeta(**{**META.__dict__, "account_id": "act_999",
                                  "window_start": date(2026, 10, 1)}), SCHEMA, [OCT])  # fmt: skip
    days = [date(2026, 9, 29) + timedelta(days=i) for i in range(6)]  # 09-29 .. 10-04
    coverage = LakeCoverage(
        lake,
        {
            "conn-any": ConnectionLake("meta_ads"),
            "conn-both": ConnectionLake("meta_ads", ("act_123", "act_999")),
        },
    )
    assert coverage.covered_days("conn-any", "insights_daily") == set(days)
    assert coverage.covered_days("conn-both", "insights_daily") == {date(2026, 10, 1), date(2026, 10, 2)}
    assert coverage.covered_days("conn-any", "other_stream") == set()
    assert coverage.covered_days("conn-unknown", "insights_daily") == set()


def test_baseline_cache_keeps_the_dedupe_without_reading_the_whole_manifest(
    lake: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P11.53: the same content written twice still writes no second file, also across writer instances (one
    per pull job), and the baseline no longer reads the whole manifest per pull."""
    clock = Clock()
    first = LakeWriter(lake, clock=clock).write_pull(META, SCHEMA, [OCT, SEP])

    def whole_manifest(_lake: Path) -> None:
        raise AssertionError("the baseline read the whole manifest")

    monkeypatch.setattr("mia.lake.writer.LakeIndex.read", whole_manifest)
    second = LakeWriter(lake, clock=clock).write_pull(META, SCHEMA, [OCT, SEP])
    third = LakeWriter(lake, clock=clock).write_pull(META, SCHEMA, [OCT, SEP])
    assert (second.status, second.same_as, second.files) == ("unchanged", first.pull_id, ())
    assert (third.status, third.same_as) == ("unchanged", first.pull_id)
    assert len(parquet_files(lake)) == 2

    changed = LakeWriter(lake, clock=clock).write_pull(META, SCHEMA, [OCT])
    assert changed.status == "written"
    again = LakeWriter(lake, clock=clock).write_pull(META, SCHEMA, [OCT])
    assert (again.status, again.same_as) == ("unchanged", changed.pull_id)
    assert len(parquet_files(lake)) == 3


def test_baseline_cache_sees_records_written_by_others_and_a_restore(lake: Path) -> None:
    """A pull record another writer committed is the next baseline; a lake restored to an earlier state (a
    record vanished) resets the cache instead of deduping against a pull that is gone."""
    import shutil

    clock = Clock()
    writer = LakeWriter(lake, clock=clock)
    writer.write_pull(META, SCHEMA, [SEP])
    snapshot = lake.parent / "snapshot"
    shutil.copytree(lake, snapshot)
    other = LakeWriter(lake, clock=clock).write_pull(META, SCHEMA, [OCT])
    assert writer.write_pull(META, SCHEMA, [OCT]).same_as == other.pull_id

    for path in lake.rglob("*"):
        path.chmod(0o700)
    shutil.rmtree(lake)
    shutil.copytree(snapshot, lake)  # the restore: the OCT pulls are gone
    restored = writer.write_pull(META, SCHEMA, [OCT])
    assert restored.status == "written", "no baseline against a pull the restore removed"
