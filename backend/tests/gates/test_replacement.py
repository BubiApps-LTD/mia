# SPDX-License-Identifier: AGPL-3.0-only

"""replacement:test (V-02): acceptance test for P0.10.

Every stream declares a replacement rule (``append``, ``keyed_upsert``, ``replace_scope``). ``core`` is
derived from the pulls by that rule: precedence follows the source's own revision order (not
``pulled_at``), an incomplete pull (truncated pagination) is never published, an empty complete pull is an
explicit empty scope, a row that disappears in a newer ``replace_scope`` pull leaves ``core`` and stays in
``hist`` as retracted, and ``as_of`` sees only pulls made up to that time.

The cases run against a reference model and must catch a row-level "latest pulled_at wins" resolver and a
resolver that ignores ``as_of``. Since P1.05 the same cases also run against the real
``mia.lake.replacement.resolve`` (``Resolve`` signature below).
"""

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime

import pytest

from tests.gates._real import real_impl

Row = tuple[str, str, str]  # (scope, key, value)


@dataclass(frozen=True)
class Pull:
    pull_id: str
    scope: str  # e.g. account x day
    source_revision: int  # the source's own order (processingDate, GCS generation, report time)
    pulled_at: datetime
    complete: bool  # False = pagination was truncated
    rows: tuple[tuple[str, str], ...]  # (key, value)


@dataclass(frozen=True)
class Resolved:
    core: frozenset[Row]
    retracted: frozenset[Row]  # rows kept in hist with retracted_at


Resolve = Callable[[str, Sequence[Pull], datetime | None], Resolved]


def t(hour: int) -> datetime:
    return datetime(2026, 10, 1, hour, tzinfo=UTC)


def pull(
    pid: str, rev: int, hour: int, rows: dict[str, str], scope: str = "a1|d1", *, complete: bool = True
) -> Pull:
    return Pull(pid, scope, rev, t(hour), complete, tuple(rows.items()))


@dataclass(frozen=True)
class Case:
    rule: str
    pulls: tuple[Pull, ...]
    core: frozenset[Row]
    retracted: frozenset[Row] | None = None  # None = not asserted
    as_of: datetime | None = None


def rows(*items: tuple[str, str], scope: str = "a1|d1") -> frozenset[Row]:
    return frozenset((scope, k, v) for k, v in items)


CASES: dict[str, Case] = {
    "missing_row": Case(
        "replace_scope",
        (pull("p1", 1, 1, {"a": "1", "b": "2"}), pull("p2", 2, 2, {"a": "3"})),
        core=rows(("a", "3")),
        retracted=rows(("b", "2")),
    ),
    "truncated_pagination": Case(
        "replace_scope",
        (pull("p1", 1, 1, {"a": "1", "b": "2"}), pull("p2", 2, 2, {"a": "9"}, complete=False)),
        core=rows(("a", "1"), ("b", "2")),
        retracted=frozenset(),
    ),
    "out_of_order_download": Case(
        "replace_scope",
        (pull("p1", 2, 1, {"a": "5"}), pull("p2", 1, 2, {"a": "4", "z": "0"})),
        core=rows(("a", "5")),
    ),
    "out_of_order_keyed": Case(
        "keyed_upsert",
        (pull("p1", 2, 1, {"a": "5"}), pull("p2", 1, 2, {"a": "4"})),
        core=rows(("a", "5")),
    ),
    "empty_scope": Case(
        "replace_scope",
        (pull("p1", 1, 1, {"a": "1"}), pull("p2", 2, 2, {})),
        core=frozenset(),
        retracted=rows(("a", "1")),
    ),
    "as_of": Case(
        "replace_scope",
        (pull("p1", 1, 1, {"a": "1", "b": "2"}), pull("p2", 2, 3, {"a": "3"})),
        core=rows(("a", "1"), ("b", "2")),
        retracted=frozenset(),
        as_of=t(2),
    ),
    # ADR-0026 (P7.06): as_of for the other two rules
    "as_of_keyed": Case(
        "keyed_upsert",
        (pull("p1", 1, 1, {"a": "1", "b": "2"}), pull("p2", 2, 3, {"a": "3"})),
        core=rows(("a", "1"), ("b", "2")),
        as_of=t(2),
    ),
    "as_of_append": Case(
        "append",
        (pull("p1", 1, 1, {"e1": "x"}), pull("p2", 2, 3, {"e2": "y"})),
        core=rows(("e1", "x")),
        as_of=t(2),
    ),
    "scopes_are_independent": Case(
        "replace_scope",
        (pull("p1", 1, 1, {"a": "1"}), pull("p2", 2, 2, {"a": "7"}, scope="a1|d2")),
        core=rows(("a", "1")) | rows(("a", "7"), scope="a1|d2"),
    ),
    "keyed_upsert_keeps_absent_keys": Case(
        "keyed_upsert",
        (pull("p1", 1, 1, {"a": "1", "b": "2"}), pull("p2", 2, 2, {"a": "3"})),
        core=rows(("a", "3"), ("b", "2")),
    ),
    "append_keeps_events": Case(
        "append",
        (
            pull("p1", 1, 1, {"e1": "x"}),
            pull("p2", 2, 2, {"e2": "y"}),
            pull("p3", 3, 3, {"e3": "z"}, complete=False),
        ),
        core=rows(("e1", "x"), ("e2", "y")),
    ),
}


def violations(resolve: Resolve) -> list[str]:
    """Names of the cases the resolver gets wrong."""
    failed = []
    for name, case in CASES.items():
        got = resolve(case.rule, case.pulls, case.as_of)
        if got.core != case.core or (case.retracted is not None and got.retracted != case.retracted):
            failed.append(name)
    return failed


# --- reference model and probes ---------------------------------------------------------------------


def reference(rule: str, pulls: Sequence[Pull], as_of: datetime | None) -> Resolved:
    seen = [p for p in pulls if p.complete and (as_of is None or p.pulled_at <= as_of)]
    order = sorted(seen, key=lambda p: (p.source_revision, p.pulled_at))
    if rule == "append":
        return Resolved(frozenset((p.scope, k, v) for p in order for k, v in p.rows), frozenset())
    if rule == "keyed_upsert":
        latest: dict[tuple[str, str], str] = {}
        for p in order:
            latest.update({(p.scope, k): v for k, v in p.rows})
        return Resolved(frozenset((s, k, v) for (s, k), v in latest.items()), frozenset())
    assert rule == "replace_scope"
    winner: dict[str, Pull] = {p.scope: p for p in order}
    core = frozenset((p.scope, k, v) for p in winner.values() for k, v in p.rows)
    kept = {(s, k) for s, k, _ in core}
    retracted = frozenset(
        (p.scope, k, v)
        for p in order
        if p is not winner[p.scope]
        for k, v in p.rows
        if (p.scope, k) not in kept
    )
    return Resolved(core, retracted)


def latest_pulled_row_wins(rule: str, pulls: Sequence[Pull], as_of: datetime | None) -> Resolved:
    """The ghost-row bug: row-level latest ``pulled_at``, partial pulls included."""
    latest: dict[tuple[str, str], str] = {}
    for p in sorted(pulls, key=lambda p: p.pulled_at):
        if as_of is None or p.pulled_at <= as_of:
            latest.update({(p.scope, k): v for k, v in p.rows})
    return Resolved(frozenset((s, k, v) for (s, k), v in latest.items()), frozenset())


def ignores_as_of(rule: str, pulls: Sequence[Pull], as_of: datetime | None) -> Resolved:
    return reference(rule, pulls, None)


def test_reference_model_satisfies_every_case() -> None:
    assert violations(reference) == []


def test_real_resolver_satisfies_every_case() -> None:
    resolve = real_impl("mia.lake.replacement", "resolve", "replacement:test")
    assert resolve is not None, "mia.lake.replacement must exist since P1.05"
    assert violations(resolve) == []


@pytest.mark.parametrize(
    ("probe", "caught"),
    [
        (
            latest_pulled_row_wins,
            {
                "missing_row",
                "truncated_pagination",
                "out_of_order_download",
                "out_of_order_keyed",
                "empty_scope",
            },
        ),
        (ignores_as_of, {"as_of", "as_of_keyed", "as_of_append"}),
    ],
)
def test_cases_fail_on_a_broken_resolver(probe: Resolve, caught: set[str]) -> None:
    assert caught <= set(violations(probe))
