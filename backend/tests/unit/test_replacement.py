# SPDX-License-Identifier: AGPL-3.0-only

"""Acceptance test for P1.05: replacement rules (V-02).

``mia.lake.replacement.resolve`` applies a stream's replacement rule (``append``, ``keyed_upsert``,
``replace_scope``) to its complete pulls, ordered by the source's own revision; truncated pulls are never
published, an empty complete pull is an explicit empty scope, and every version gets a validity interval
plus ``retracted_at`` when its row left ``core``. ``replacement:test`` runs the V-02 cases against it; the
tests here cover what the gate does not: intervals, ``retracted_at`` and the manifest helpers.
"""

from dataclasses import dataclass
from datetime import UTC, date, datetime

import pytest

from mia.lake import PullRecord
from mia.lake.replacement import INFINITY, data_pull_id, publishable, resolve


@dataclass(frozen=True)
class P:
    pull_id: str
    scope: str
    source_revision: object
    pulled_at: datetime
    complete: bool
    rows: tuple[tuple[str, str], ...]


def t(hour: int) -> datetime:
    return datetime(2026, 10, 1, hour, tzinfo=UTC)


def p(
    pid: str, rev: object, hour: int, rows: dict[str, str], *, scope: str = "s", complete: bool = True
) -> P:
    return P(pid, scope, rev, t(hour), complete, tuple(rows.items()))


def test_replace_scope_marks_disappeared_row_retracted_at_the_replacing_pull() -> None:
    got = resolve("replace_scope", [p("p1", 1, 1, {"a": "1", "b": "2"}), p("p2", 2, 2, {"a": "3"})], None)
    assert got.core == {("s", "a", "3")}
    assert got.retracted == {("s", "b", "2")}
    assert got.retracted_at[("s", "b", "2")] == t(2)
    intervals = {(v.pull_id, v.key): (v.valid_from, v.valid_to) for v in got.versions}
    assert intervals == {
        ("p1", "a"): (t(1), t(2)),
        ("p1", "b"): (t(1), t(2)),
        ("p2", "a"): (t(2), INFINITY),
    }


def test_stale_download_never_wins_and_has_no_interval() -> None:
    got = resolve("replace_scope", [p("p1", 2, 1, {"a": "5"}), p("p2", 1, 2, {"a": "4", "z": "0"})], None)
    assert got.core == {("s", "a", "5")}
    stale = [v for v in got.versions if v.pull_id == "p2"]
    assert stale
    assert all(v.valid_from is None and v.valid_to is None for v in stale)
    assert got.retracted_at[("s", "z", "0")] == t(2)  # known to be absent once it was pulled


def test_truncated_pull_never_reaches_versions() -> None:
    got = resolve("replace_scope", [p("p1", 1, 1, {"a": "1"}), p("p2", 2, 2, {}, complete=False)], None)
    assert got.core == {("s", "a", "1")}
    assert {v.pull_id for v in got.versions} == {"p1"}


def test_explicit_empty_scope_retracts_everything() -> None:
    got = resolve("replace_scope", [p("p1", 1, 1, {"a": "1"}), p("p2", 2, 2, {})], None)
    assert got.core == frozenset()
    assert got.retracted_at == {("s", "a", "1"): t(2)}


def test_row_that_returns_is_not_retracted() -> None:
    pulls = [p("p1", 1, 1, {"a": "1"}), p("p2", 2, 2, {}), p("p3", 3, 3, {"a": "1"})]
    got = resolve("replace_scope", pulls, None)
    assert got.core == {("s", "a", "1")}
    assert got.retracted == frozenset()


def test_keyed_upsert_supersedes_without_retracting() -> None:
    got = resolve("keyed_upsert", [p("p1", 1, 1, {"a": "1", "b": "2"}), p("p2", 2, 2, {"a": "3"})], None)
    assert got.core == {("s", "a", "3"), ("s", "b", "2")}
    assert got.retracted == frozenset()
    old = next(v for v in got.versions if v.pull_id == "p1" and v.key == "a")
    assert (old.valid_from, old.valid_to) == (t(1), t(2))


def test_append_keeps_every_complete_event() -> None:
    pulls = [
        p("p1", None, 1, {"e1": "x"}),
        p("p2", None, 2, {"e2": "y"}),
        p("p3", None, 3, {"e3": "z"}, complete=False),
    ]
    got = resolve("append", pulls, None)
    assert got.core == {("s", "e1", "x"), ("s", "e2", "y")}
    assert all(v.valid_to == INFINITY for v in got.versions)


def test_as_of_equals_the_open_intervals_at_that_time() -> None:
    pulls = [p("p1", 1, 1, {"a": "1", "b": "2"}), p("p2", 2, 3, {"a": "3"}), p("p3", 3, 5, {"c": "4"})]
    full = resolve("replace_scope", pulls, None)
    for hour in range(0, 7):
        at = resolve("replace_scope", pulls, t(hour))
        open_rows = {
            (v.scope, v.key, v.value)
            for v in full.versions
            if v.valid_from is not None and v.valid_to is not None and v.valid_from <= t(hour) < v.valid_to
        }
        assert at.core == open_rows, hour


def test_without_source_revision_pulled_at_orders() -> None:
    got = resolve("replace_scope", [p("p1", None, 1, {"a": "1"}), p("p2", None, 2, {"a": "2"})], None)
    assert got.core == {("s", "a", "2")}


def test_result_does_not_depend_on_input_order() -> None:
    pulls = [p("p1", 2, 1, {"a": "5"}), p("p2", 1, 2, {"a": "4"}), p("p3", 2, 3, {"b": "1"})]
    assert resolve("replace_scope", pulls, None) == resolve("replace_scope", list(reversed(pulls)), None)


def test_unknown_rule_is_rejected() -> None:
    with pytest.raises(ValueError, match="replacement rule"):
        resolve("latest_wins", [], None)


def record(
    pid: str, *, complete: bool = True, status: str = "written", same_as: str | None = None
) -> PullRecord:
    return PullRecord(
        pull_id=pid,
        source="demo",
        stream="ads",
        account_id="a1",
        pulled_at=t(1),
        window_start=date(2026, 10, 1),
        window_end=date(2026, 10, 1),
        source_revision=None,
        complete=complete,
        api_version=None,
        content_hash="h",
        rows=0 if status == "empty" else 1,
        status=status,  # type: ignore[arg-type]
        same_as=same_as,
    )


def test_manifest_helpers_publish_complete_pulls_and_follow_unchanged_records() -> None:
    records = [
        record("p1"),
        record("p2", complete=False),
        record("p3", status="unchanged", same_as="p1"),
        record("p4", status="empty"),
    ]
    assert [r.pull_id for r in publishable(records)] == ["p1", "p3", "p4"]
    assert [data_pull_id(r) for r in publishable(records)] == ["p1", "p1", "p4"]
