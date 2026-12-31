# SPDX-License-Identifier: AGPL-3.0-only

"""warehouse:rebuild (U-04, T-04): acceptance test for P0.10.

A build from raw from scratch must equal the incremental build that ran batch by batch, for every split
of the same raw data, and a build must be deterministic: the same raw input gives the same tables, in
whatever order the raw files are listed.

The checks run against a reference builder that recomputes only changed partitions, and must catch an
incremental builder that upserts by arrival order and a builder that stamps its output with the build
time. Since P1.06 the same checks also run against ``mia.warehouse.builder.BUILDER`` (``Builder`` protocol
below), which feeds the raw batches through the real warehouse builder.
"""

import itertools
import time
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

import pytest

from tests._many_pulls import run_limited, write_many_pulls
from tests.gates._real import real_impl

RawRow = tuple[str, str, int, str]  # (partition, key, source_revision, value)
Batch = tuple[RawRow, ...]
Tables = dict[str, frozenset[tuple[object, ...]]]


class Builder(Protocol):
    def empty(self) -> object: ...
    def apply(self, state: object, batch: Batch) -> object: ...  # one incremental run
    def tables(self, state: object) -> Tables: ...


RAW: Batch = (
    ("2026-10-01", "c1", 1, "10"),
    ("2026-10-01", "c2", 1, "20"),
    ("2026-10-02", "c1", 1, "11"),
    ("2026-10-01", "c1", 3, "12"),  # restatement
    ("2026-10-03", "c3", 1, "30"),
    ("2026-10-01", "c1", 2, "99"),  # older revision arriving late
    ("2026-10-02", "c2", 1, "21"),
    ("2026-10-03", "c3", 2, "31"),
)


def full(builder: Builder, raw: Batch) -> Tables:
    return builder.tables(builder.apply(builder.empty(), raw))


def incremental(builder: Builder, batches: Sequence[Batch]) -> Tables:
    state = builder.empty()
    for batch in batches:
        state = builder.apply(state, batch)
    return builder.tables(state)


def splits(raw: Batch) -> list[list[Batch]]:
    """Every split of ``raw`` into consecutive batches at one or two cut points, plus one row per batch."""
    out = [[raw[i : i + 1] for i in range(len(raw))]]
    for a, b in itertools.combinations(range(1, len(raw)), 2):
        out.append([raw[:a], raw[a:b], raw[b:]])
    return out


def violations(builder: Builder) -> list[str]:
    found = []
    expected = full(builder, RAW)
    if full(builder, RAW) != expected:
        found.append("not_deterministic")
    if full(builder, tuple(reversed(RAW))) != expected:
        found.append("depends_on_raw_order")
    if any(incremental(builder, batches) != expected for batches in splits(RAW)):
        found.append("incremental_differs_from_full")
    return found


# --- reference builder and probes -------------------------------------------------------------------


@dataclass
class State:
    raw: dict[str, set[RawRow]] = field(default_factory=dict)  # partition -> raw rows
    core: dict[str, frozenset[tuple[object, ...]]] = field(default_factory=dict)  # partition -> core rows


class Reference:
    """Incremental: only the partitions touched by a batch are recomputed, from all of their raw rows."""

    def empty(self) -> object:
        return State()

    def apply(self, state: object, batch: Batch) -> object:
        assert isinstance(state, State)
        new = State({p: set(r) for p, r in state.raw.items()}, dict(state.core))
        for row in batch:
            new.raw.setdefault(row[0], set()).add(row)
        for partition in {row[0] for row in batch}:
            latest: dict[str, tuple[int, str]] = {}
            for _, key, rev, value in new.raw[partition]:
                latest[key] = max(latest.get(key, (rev, value)), (rev, value))
            new.core[partition] = frozenset((partition, k, v) for k, (_, v) in latest.items())
        return new

    def tables(self, state: object) -> Tables:
        assert isinstance(state, State)
        return {
            "core.campaign_days": frozenset().union(*state.core.values()),
            "hist.campaign_day_versions": frozenset().union(*state.raw.values()),
        }


class ArrivalOrderUpsert(Reference):
    """Bug: the incremental run overwrites with whatever arrived last, ignoring the source revision."""

    def apply(self, state: object, batch: Batch) -> object:
        assert isinstance(state, State)
        new = State({p: set(r) for p, r in state.raw.items()}, dict(state.core))
        for partition, key, rev, value in batch:
            new.raw.setdefault(partition, set()).add((partition, key, rev, value))
            kept = {r for r in new.core.get(partition, frozenset()) if r[1] != key}
            new.core[partition] = frozenset({*kept, (partition, key, value)})
        return new


class BatchOnlyRecompute(Reference):
    """Bug: a touched partition is recomputed from the new batch only, dropping its earlier raw rows."""

    def apply(self, state: object, batch: Batch) -> object:
        assert isinstance(state, State)
        only_batch = Reference().apply(State(), batch)
        assert isinstance(only_batch, State)
        merged = State({p: set(r) for p, r in state.raw.items()}, {**state.core, **only_batch.core})
        for row in batch:
            merged.raw.setdefault(row[0], set()).add(row)
        return merged


class StampsBuildTime(Reference):
    """Bug: a ``built_at`` column makes two builds of the same raw data differ."""

    def tables(self, state: object) -> Tables:
        out = super().tables(state)
        out["meta.build"] = frozenset({(time.perf_counter_ns(),)})
        return out


def test_splits_cover_the_raw_data() -> None:
    assert all(sum(batches, ()) == RAW for batches in splits(RAW))
    assert len(splits(RAW)) > 20


def test_reference_builder_rebuilds_identically() -> None:
    assert violations(Reference()) == []


def test_real_builder_rebuilds_identically() -> None:
    builder = real_impl("mia.warehouse.builder", "BUILDER", "warehouse:rebuild")
    assert builder is not None, "mia.warehouse.builder must exist since P1.06"
    assert violations(builder) == []


@pytest.mark.parametrize(
    ("probe", "caught"),
    [
        (ArrivalOrderUpsert(), {"depends_on_raw_order"}),
        (BatchOnlyRecompute(), {"incremental_differs_from_full"}),
        (StampsBuildTime(), {"not_deterministic"}),
    ],
)
def test_checks_fail_on_a_broken_builder(probe: Builder, caught: set[str]) -> None:
    assert caught <= set(violations(probe))


# --- P11.29: a lake of many pull files and the open-file limit --------------------------------------------

MANY_FILES = 3_000
"""The pilot lake held about 13,000 Play bucket pull files; 3,000 exhaust a soft nofile of 128 on every
machine (P12.10: at 512 a machine with a fast disk closes files in time)."""


def test_rebuild_of_many_pull_files_needs_the_raised_open_file_limit(tmp_path: Path) -> None:
    # The pilot's failure, reproduced: the build connection's parallel scan of one raw stream opens more
    # Parquet files than a soft nofile of 128 allows; after raise_nofile() the same process builds the
    # store install models. The build threads are pinned, so the result does not depend on the CPU count.
    lake = tmp_path / "lake"
    write_many_pulls(lake, MANY_FILES)
    target = str(tmp_path / "mia.duckdb")
    low = run_limited(128, "build", str(lake), target, "2")
    assert "Too many open files" in str(low.get("error")), low
    raised = run_limited(128, "build", str(lake), target, "2", "raise")
    assert "error" not in raised, raised
    tables = raised["tables"]
    assert isinstance(tables, list)
    assert {"core.store_installs_daily", "hist.store_installs_daily_versions"} <= set(tables)
    assert raised["raw_rows"] == MANY_FILES
