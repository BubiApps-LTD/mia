# SPDX-License-Identifier: AGPL-3.0-only

"""One stream status per (connection, stream) (P14.15): the pull summary of ``meta.pulls`` attributed to the
connection that owns each lake account.

``meta.pulls`` is keyed by connector and lake account, the scheduler's jobs by connection. ``attribute_pulls``
gives every per-account pull summary (``GenerationMeta.account_pulls``) to the connections whose recorded lake
accounts (``connection_lake_accounts``) hold it, so ``sync_status``, ``mia_overview``, ``project_overview``
and the panel's Data page read one row per connection and stream with the jobs of the same connection:

- An account belongs to a connection that recorded it or any account it is a part of
  (``mia.lake.accounts.account_family``): a GA4 ``agent_reports`` pull of ``<property>:<report>`` belongs to
  the property's connection.
- A connection with no recorded account owns every account of its connector while it is that connector's
  only connection (pulls before revision 0023).
- A pull no connection claims (a deleted connection's account) has no connection: ``connection_id`` is
  ``None``; only a scope that sees every connection (portfolio) lists it.

Freshness fields (V-02): ``last_complete`` is the newest complete pull (truncated pulls are never published);
``covered_through`` is the newest ``source_date`` complete pulls wrote (``meta.pulls.data_end``), never the
requested window end and never a day of an empty pull; ``requested_through`` is how far MIA asked.
"""

from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime

from mia.lake.accounts import account_family
from mia.state.projects import ProjectSnapshot


@dataclass(frozen=True)
class StreamPulls:
    source: str
    stream: str
    pulls: int
    last_pull: datetime | None
    last_complete: datetime | None
    last_status: str | None
    covered_through: str | None
    truncated: int
    account_id: str | None = None
    """The lake account of a per-account row (``GenerationMeta.account_pulls``); ``None`` when merged."""
    requested_through: str | None = None
    """The newest day complete pulls asked for: the window end, capped at the day of the pull."""


def merge_pulls(rows: Iterable[StreamPulls]) -> list[StreamPulls]:
    """Per-account pull summaries merged per ``(source, stream)`` (the newest pull's status wins)."""
    groups: dict[tuple[str, str], list[StreamPulls]] = {}
    for r in rows:
        groups.setdefault((r.source, r.stream), []).append(r)
    out: list[StreamPulls] = []
    for (source, stream), group in sorted(groups.items()):
        newest = max(
            group, key=lambda r: (r.last_pull is not None, r.last_pull or datetime.min.replace(tzinfo=UTC))
        )
        last = [r.last_pull for r in group if r.last_pull is not None]
        complete = [r.last_complete for r in group if r.last_complete is not None]
        covered = [r.covered_through for r in group if r.covered_through is not None]
        requested = [r.requested_through for r in group if r.requested_through is not None]
        out.append(
            StreamPulls(
                source,
                stream,
                sum(r.pulls for r in group),
                max(last) if last else None,
                max(complete) if complete else None,
                newest.last_status,
                max(covered) if covered else None,
                sum(r.truncated for r in group),
                requested_through=max(requested) if requested else None,
            )
        )
    return out


@dataclass(frozen=True)
class OwnAccounts:
    """The lake accounts a set of connections wrote (``connection_lake_accounts``, P11.47, U-09).

    A connection with no recorded account (pulls before revision 0023) owns every account of its connector
    only while it is that connector's one connection: no other project can own one of them then. An account
    that is a part of an owned account (``<account>:<part>``) is owned too (P14.15)."""

    accounts: frozenset[tuple[str, str]]
    whole_sources: frozenset[str]

    @classmethod
    def of(
        cls,
        snapshot: ProjectSnapshot,
        connection_ids: Collection[str],
        recorded: Mapping[str, frozenset[tuple[str, str]]],
    ) -> "OwnAccounts":
        accounts: set[tuple[str, str]] = set()
        whole: set[str] = set()
        for c in snapshot.connections:
            if c.connection_id not in connection_ids:
                continue
            mine = recorded.get(c.connection_id, frozenset())
            accounts |= mine
            if not mine and sum(1 for o in snapshot.connections if o.source == c.source) == 1:
                whole.add(c.source)
        return cls(frozenset(accounts), frozenset(whole))

    def holds(self, source: str, account_id: str | None) -> bool:
        if source in self.whole_sources:
            return True
        if account_id is None:
            return False
        return any((source, a) in self.accounts for a in account_family(account_id))


StatusKey = tuple[str | None, str, str]
"""(connection ID or ``None`` for an unclaimed pull, connector, stream)."""


def attribute_pulls(
    snapshot: ProjectSnapshot,
    account_pulls: Iterable[StreamPulls],
    recorded: Mapping[str, frozenset[tuple[str, str]]],
    connection_ids: Collection[str] | None = None,
) -> dict[StatusKey, StreamPulls]:
    """The pull summary per (connection, connector, stream) of ``connection_ids`` (``None`` = every
    connection, and the pulls none claims under a ``None`` connection)."""
    owners = [
        (c.connection_id, OwnAccounts.of(snapshot, {c.connection_id}, recorded))
        for c in sorted(snapshot.connections, key=lambda c: c.connection_id)
        if connection_ids is None or c.connection_id in connection_ids
    ]
    groups: dict[StatusKey, list[StreamPulls]] = {}
    for p in account_pulls:
        claimed: list[str | None] = [cid for cid, own in owners if own.holds(p.source, p.account_id)]
        if not claimed and connection_ids is None:
            claimed = [None]
        for cid in claimed:
            groups.setdefault((cid, p.source, p.stream), []).append(p)
    out: dict[StatusKey, StreamPulls] = {}
    for key, rows in groups.items():
        [merged] = merge_pulls(rows)
        out[key] = merged
    return out
