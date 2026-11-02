# SPDX-License-Identifier: AGPL-3.0-only

"""The ``replace_scope`` core models follow the pull records, not only the rows (V-02, V-08).

- An empty complete pull is an explicit empty scope: the account days of its window leave ``core`` when it
  is the newest revision, even though it wrote no Parquet rows.
- An ``unchanged`` pull keeps its own revision and pull time for precedence; only its rows are read from
  the pull named in ``same_as``. A newer revision of an identical re-pull beats an older, different pull.

Every ``replace_scope`` model is checked: ad performance, conversions and store installs.
"""

import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import duckdb
import pyarrow as pa
import pytest

from mia.demo.generator import ASC_SCHEMA, CONVERSIONS_SCHEMA, PERF_SCHEMA, PLAY_SCHEMA
from mia.lake import LakeWriter, PullMeta
from mia.state.projects import ProjectSnapshot
from mia.warehouse import load_models
from mia.warehouse.graph import models_dir
from tests._versions_oracle import rebuild_checked as rebuild_warehouse

D1, D2, FILLER_DAY = date(2026, 8, 1), date(2026, 8, 2), date(2026, 7, 1)
ACC = "acc-1"


class Clock:
    def __init__(self) -> None:
        self.now = datetime(2026, 9, 1, tzinfo=UTC)

    def __call__(self) -> datetime:
        self.now += timedelta(hours=1)
        return self.now


def _perf(day: date, key: str, value: int) -> dict[str, Any]:
    return {
        "source_date": day,
        "source_tz": "UTC",
        "campaign_id": key,
        "country": "US",
        "spend": Decimal(value),
        "currency": "USD",
        "impressions": value,
        "clicks": 1,
        "installs_reported": 1,
    }


def _conv(day: date, key: str, value: int) -> dict[str, Any]:
    return {
        "source_date": day,
        "source_tz": "UTC",
        "campaign_id": key,
        "measurement_product": "observed",
        "action_type": "install",
        "value_count": value,
    }


def _asc(day: date, key: str, value: int) -> dict[str, Any]:
    return {
        "source_date": day,
        "app_ref": key,
        "country": "US",
        "first_time_downloads": value,
        "redownloads": 0,
    }


def _play(day: date, key: str, value: int) -> dict[str, Any]:
    return {
        "source_date": day,
        "app_ref": key,
        "country": "US",
        "daily_user_installs": value,
        "install_events": 0,
    }


@dataclass(frozen=True)
class Case:
    model: str
    stream: str
    source: str
    schema: pa.Schema
    row: Callable[[date, str, int], dict[str, Any]]
    others: tuple[tuple[str, pa.Schema, Callable[[date, str, int], dict[str, Any]]], ...]
    key: str
    value: str
    revision: str | None
    """The model's revision column (store installs has none)."""


CASES = [
    Case(
        "core.ad_perf_campaign_country_daily",
        "campaign_country_daily",
        "google_ads",
        PERF_SCHEMA,
        _perf,
        tuple((s, PERF_SCHEMA, _perf) for s in ("apple_ads", "meta_ads", "tiktok_ads")),
        "campaign_id",
        "impressions",
        "source_revision",
    ),
    Case(
        "core.ad_conversions_daily",
        "conversions_daily",
        "google_ads",
        CONVERSIONS_SCHEMA,
        _conv,
        (("meta_ads", CONVERSIONS_SCHEMA, _conv),),
        "campaign_id",
        "value_count",
        "source_revision",
    ),
    Case(
        "core.store_installs_daily",
        "installs_daily",
        "app_store_connect",
        ASC_SCHEMA,
        _asc,
        (("google_play", PLAY_SCHEMA, _play),),
        "store_app_ref",
        "first_time_installs",
        None,
    ),
]


def _write(
    writer: LakeWriter,
    case: Case,
    window: tuple[date, date],
    revision: str,
    rows: list[tuple[date, str, int]],
) -> Any:
    meta = PullMeta(case.source, case.stream, ACC, window[0], window[1], source_revision=revision)
    batch = pa.RecordBatch.from_pylist([case.row(d, k, v) for d, k, v in rows], schema=case.schema)
    return writer.write_pull(meta, case.schema, [batch])


def _fill_other_streams(writer: LakeWriter, case: Case) -> None:
    """One row in every other stream the model unions, so no input view is missing."""
    for source, schema, row in case.others:
        meta = PullMeta(source, case.stream, "other", FILLER_DAY, FILLER_DAY, source_revision="1")
        batch = pa.RecordBatch.from_pylist([row(FILLER_DAY, "x", 1)], schema=schema)
        writer.write_pull(meta, schema, [batch])


def _core(tmp_path: Path, case: Case) -> list[tuple[Any, ...]]:
    target = tmp_path / "mia.duckdb"
    rebuild_warehouse(tmp_path / "lake", target, load_models(models_dir()), None, ProjectSnapshot())
    revision = case.revision or "NULL"
    with duckdb.connect(str(target), read_only=True) as conn:
        return conn.execute(
            f"SELECT source_date, {case.key}, {case.value}, {revision}, pull_id FROM {case.model}"  # noqa: S608
            f" WHERE account_id = '{ACC}' ORDER BY ALL"
        ).fetchall()


@pytest.mark.parametrize("case", CASES, ids=lambda c: c.model)
def test_an_empty_newer_revision_removes_the_scope(tmp_path: Path, case: Case) -> None:
    writer = LakeWriter(tmp_path / "lake", clock=Clock())
    _fill_other_streams(writer, case)
    _write(writer, case, (D1, D2), "1", [(D1, "c1", 10), (D2, "c1", 11)])
    empty = _write(writer, case, (D1, D1), "2", [])
    assert empty.status == "empty"

    rows = _core(tmp_path, case)

    assert [(d, k, v) for d, k, v, _, _ in rows] == [(D2, "c1", 11)]  # D1 was restated to nothing


@pytest.mark.parametrize("case", CASES, ids=lambda c: c.model)
def test_an_unchanged_repull_keeps_its_own_precedence(tmp_path: Path, case: Case) -> None:
    writer = LakeWriter(tmp_path / "lake", clock=Clock())
    _fill_other_streams(writer, case)
    p1 = _write(writer, case, (D1, D2), "1", [(D1, "c1", 10), (D2, "c1", 12)])
    _write(writer, case, (D1, D1), "2", [(D1, "c1", 20)])  # a different window, revision 2
    p3 = _write(writer, case, (D1, D2), "3", [(D1, "c1", 10), (D2, "c1", 12)])
    assert (p3.status, p3.same_as) == ("unchanged", p1.pull_id)

    rows = _core(tmp_path, case)

    assert [(d, k, v) for d, k, v, _, _ in rows] == [(D1, "c1", 10), (D2, "c1", 12)]  # revision 3 wins
    assert {pid for *_, pid in rows} == {p3.pull_id}  # the winning pull, not the one holding the file
    if case.revision is not None:
        assert {rev for _, _, _, rev, _ in rows} == {"3"}


PICKS_NO_WINNER = {
    "link/transaction_xref.sql": "lists every copy of a store transaction (DISTINCT ids); no revision wins",
}
"""Models that read a revisioned stream without choosing one revision over another."""


def _revision_readers() -> list[tuple[str, str, str, str]]:
    """``(source, stream, declared revision, model file)`` for every model reading a stream whose connector
    declares a ``source_revision`` (its raw view, or its pulls in ``raw.published_pulls``)."""
    from mia.connectors.base import ConnectorSpec
    from mia.connectors.registry import CONNECTORS

    root = models_dir()
    models = {p: p.read_text(encoding="utf-8") for p in sorted(root.rglob("*.sql"))}
    out: list[tuple[str, str, str, str]] = []
    for factory in CONNECTORS:
        connector = factory()
        spec = getattr(connector, "spec", None)
        assert isinstance(spec, ConnectorSpec), connector.id
        for stream in spec.streams:
            revision = stream.replacement.source_revision
            if revision is None:
                continue
            reads = re.compile(
                rf"raw\.{connector.id}__{stream.name}\b"
                rf"|source\s*=\s*'{connector.id}'\s+AND\s+stream\s*=\s*'{stream.name}'"
            )
            out += [
                (connector.id, stream.name, revision, path.relative_to(root).as_posix())
                for path, text in models.items()
                if reads.search(text)
            ]
    return out


def test_every_model_of_a_revisioned_stream_ranks_its_pulls_by_the_revision() -> None:
    """V-02 (P5 review RX-3): a stream whose connector declares a ``source_revision`` is ranked by it before
    the pull time in every model that reads it, so an older revision that completes later never wins (in a
    ``hist`` versions model: never becomes a version core showed)."""
    readers = _revision_readers()
    assert ("bigquery_bridge", "events", "last_modified_time", "core/firebase_events.sql") in readers
    unranked = []
    for source, stream, revision, model in readers:
        if model in PICKS_NO_WINNER:
            continue
        text = (models_dir() / model).read_text(encoding="utf-8")
        orders = re.findall(r"ORDER BY\s+([^)]*)\)", text)
        first = re.compile(rf"(?:coalesce\()?(?:\w+\.)?(?:source_revision|{revision})\b")
        # a hist versions model replays its pulls in pulled_at order and ranks them by a precedence struct
        # whose first field is the revision (P7.15)
        replayed = re.search(
            rf"struct_pack\(\s*has_revision := (?:coalesce\()?(?:\w+\.)?(?:source_revision|{revision})\b",
            text,
        )
        if not any(first.match(order) for order in orders) and not replayed:
            unranked.append((source, stream, model))
    assert unranked == []
