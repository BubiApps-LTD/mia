# SPDX-License-Identifier: AGPL-3.0-only

"""Replacement rules (V-02): which pull versions make up ``core`` and how ``hist`` marks the rest.

Every stream declares one rule (docs/connectors/framework.md, ``connector.yaml`` ``replacement.mode``):

- ``append`` (event log): every row of every complete pull is in ``core``.
- ``keyed_upsert``: per (scope, key) the row of the winning pull is in ``core``; keys absent from a newer
  pull keep their older row.
- ``replace_scope``: a scope (e.g. account x ``source_date``) is replaced **in full** by its winning pull;
  a complete pull without rows is an explicit empty scope. A row that disappears leaves ``core`` and stays
  in ``hist`` with ``retracted_at``.

Precedence is the source's own revision order, not download order: (``source_revision``, ``pulled_at``,
``pull_id``); a pull without a revision ranks by ``pulled_at``. Incomplete pulls (truncated pagination)
are never published and never reach ``hist``. ``as_of`` keeps only the pulls made up to that instant.

``resolve`` replays the complete pulls in ``pulled_at`` order and derives, for every version row, the
validity interval of docs/data/hist-layer.md (ADR-0026): ``valid_from`` = the ``pulled_at`` at which its
pull became the winner of its unit (scope, key or the row itself), ``valid_to`` = the ``pulled_at`` of the
next winner (``INFINITY`` while current); versions that never won have no interval. ``core`` equals the
versions whose interval is open. ``retracted_at`` of a row not in ``core`` is the instant since which its
(scope, key) has been absent from ``core``, but not earlier than the row's own pull. The result is a pure,
deterministic function of the pulls (T-04): input order does not matter.
"""

from collections.abc import Hashable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Final, Protocol

from mia.lake.manifest import PullRecord

RULES: Final = ("append", "keyed_upsert", "replace_scope")
INFINITY: Final = datetime.max.replace(tzinfo=UTC)
"""``valid_to`` of a current version (``'infinity'::TIMESTAMPTZ`` in DuckDB)."""

Row = tuple[Any, Any, Any]  # (scope, key, value)


class ScopedPull(Protocol):
    """One complete or truncated pull of one scope, as the warehouse builder reads it from the lake."""

    @property
    def pull_id(self) -> str: ...
    @property
    def scope(self) -> Hashable: ...
    @property
    def source_revision(self) -> Any: ...
    @property
    def pulled_at(self) -> datetime: ...
    @property
    def complete(self) -> bool: ...
    @property
    def rows(self) -> Iterable[tuple[Hashable, Hashable]]: ...


@dataclass(frozen=True)
class Version:
    """One row of one complete pull, as kept in ``hist.<fact>_versions``."""

    scope: Any
    key: Any
    value: Any
    pull_id: str
    pulled_at: datetime
    valid_from: datetime | None
    valid_to: datetime | None


@dataclass(frozen=True)
class Resolution:
    core: frozenset[Row]
    retracted: frozenset[Row]
    """Rows of complete pulls whose (scope, key) is no longer in ``core`` (``replace_scope`` only)."""
    retracted_at: Mapping[Row, datetime]
    versions: tuple[Version, ...]


def _precedence(p: ScopedPull) -> tuple[Any, ...]:
    rev = p.source_revision
    return ((0,) if rev is None else (1, rev), p.pulled_at, p.pull_id)


def resolve(rule: str, pulls: Sequence[ScopedPull], as_of: datetime | None) -> Resolution:
    """Apply ``rule`` to the complete pulls made up to ``as_of`` (all pulls when ``None``)."""
    if rule not in RULES:
        raise ValueError(f"unknown replacement rule {rule!r}; expected one of {', '.join(RULES)}")
    seen = sorted(
        (p for p in pulls if p.complete and (as_of is None or p.pulled_at <= as_of)),
        key=lambda p: (p.pulled_at, p.pull_id),
    )

    # Per pull: its distinct rows; versions are indexed by (pull_id, scope, key, value).
    rows_of = {p.pull_id: sorted(set(p.rows), key=repr) for p in seen}
    valid_from: dict[tuple[Any, ...], datetime] = {}
    valid_to: dict[tuple[Any, ...], datetime] = {}
    winner: dict[Hashable, ScopedPull] = {}  # unit -> winning pull
    absent_since: dict[tuple[Any, Any], datetime] = {}  # (scope, key) -> left core at

    def vid(p: ScopedPull, key: Any, value: Any) -> tuple[Any, ...]:
        return (p.pull_id, p.scope, key, value)

    for p in seen:
        now = p.pulled_at
        if rule == "append":
            for key, value in rows_of[p.pull_id]:
                valid_from.setdefault(vid(p, key, value), now)
            continue
        if rule == "keyed_upsert":
            for key, value in rows_of[p.pull_id]:
                unit = (p.scope, key)
                old = winner.get(unit)
                if old is not None and _precedence(old) >= _precedence(p):
                    continue
                if old is not None:
                    old_value = dict(rows_of[old.pull_id])[key]
                    valid_to[vid(old, key, old_value)] = now
                winner[unit] = p
                valid_from[vid(p, key, value)] = now
            continue
        # replace_scope
        old = winner.get(p.scope)
        if old is not None and _precedence(old) >= _precedence(p):
            continue
        new_keys = {k for k, _ in rows_of[p.pull_id]}
        if old is not None:
            for key, value in rows_of[old.pull_id]:
                valid_to[vid(old, key, value)] = now
                if key not in new_keys:
                    absent_since[(p.scope, key)] = now
        for key in new_keys:
            absent_since.pop((p.scope, key), None)
        winner[p.scope] = p
        for key, value in rows_of[p.pull_id]:
            valid_from[vid(p, key, value)] = now

    versions: list[Version] = []
    for p in seen:
        for key, value in rows_of[p.pull_id]:
            start = valid_from.get(vid(p, key, value))
            versions.append(
                Version(
                    scope=p.scope,
                    key=key,
                    value=value,
                    pull_id=p.pull_id,
                    pulled_at=p.pulled_at,
                    valid_from=start,
                    valid_to=None if start is None else valid_to.get(vid(p, key, value), INFINITY),
                )
            )
    core = frozenset((v.scope, v.key, v.value) for v in versions if v.valid_to == INFINITY)

    retracted_at: dict[Row, datetime] = {}
    if rule == "replace_scope":
        current = {(s, k) for s, k, _ in core}
        for v in versions:
            if (v.scope, v.key) in current:
                continue
            row = (v.scope, v.key, v.value)
            since = max(absent_since.get((v.scope, v.key), v.pulled_at), v.pulled_at)
            retracted_at[row] = min(retracted_at.get(row, since), since)
    return Resolution(
        core=core,
        retracted=frozenset(retracted_at),
        retracted_at=retracted_at,
        versions=tuple(sorted(versions, key=lambda v: (v.pulled_at, v.pull_id, repr(v.key), repr(v.value)))),
    )


def publishable(records: Iterable[PullRecord]) -> list[PullRecord]:
    """Manifest entries that may be published: complete pulls only (truncated pagination never is)."""
    return [r for r in records if r.complete]


def data_pull_id(record: PullRecord) -> str:
    """The pull whose files hold this entry's rows: ``same_as`` for an ``unchanged`` pull, else itself.

    An ``unchanged`` pull still counts as a pull (with its own ``pulled_at`` and revision) for precedence;
    only its rows are read from the earlier identical pull (V-08).
    """
    return record.same_as or record.pull_id
