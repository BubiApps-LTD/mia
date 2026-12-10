# SPDX-License-Identifier: AGPL-3.0-only
# ruff: noqa: S608 - every SQL name and literal here is a module constant; no input reaches the query

"""The RevenueCat REST scan's coverage, one answer for ``sync_status`` and provenance (P15.11, ADR-0032).

A bounded nightly scan reads only part of a large project's customers each night. Agents used to derive the
coverage themselves from ``raw.revenuecat__customers`` and two readings of ``details_read`` gave opposite
answers on the same generation. MIA now counts it once per published generation and lake account:

- ``customers_listed``: customers of the newest published ``customers`` pull (the list read that night);
- ``read_newest_scan``: of those, the ones that pull read in full (``details_read`` true);
- ``read_at_least_once``: listed customers with any complete read (``budget.READ_CONDITION``, the rule the
  scan budget's history uses), ``never_read`` the rest;
- ``oldest_last_read_at``: the oldest of the listed customers' newest complete reads (never-read customers
  are counted in ``never_read``, not here); ``newest_scan_at``: when the newest list was pulled;
- ``known_subscribers``: listed customers whose newest ``subscriptions`` or ``purchases`` read holding them
  had an item (the ``has_items`` rule of ``budget.read_history``), ``subscribers_not_read_newest_scan`` the
  ones of them the newest scan did not read;
- ``read_at_least_once_by_stream`` / ``never_read_by_stream``: per per-customer stream, listed customers with
  a row or marker row in that stream in any published pull. A read from before P14.11 wrote no
  ``subscription_transactions`` or ``customer_events`` rows, so it counts as never read for revenue.

Inputs are only the generation's raw views and ``raw.published_pulls`` (deterministic, T-04; nothing is
written, U-04). These are counts of MIA's own reads, sync state, not a business metric (U-01).
"""

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Final

SOURCE: Final = "revenuecat"
PER_CUSTOMER_STREAMS: Final = (
    "subscriptions",
    "purchases",
    "customer_attributes",
    "subscription_transactions",
    "customer_events",
)
"""``mia.connectors.revenuecat.connector.PER_CUSTOMER_STREAMS`` (a unit test keeps them equal)."""
ITEM_STREAMS: Final = (("subscriptions", "subscription_id"), ("purchases", "purchase_id"))
"""``budget.ITEM_STREAMS``: a non-marker row makes a customer a known subscriber (P14.10)."""
STATUS_STREAM: Final = "customers"
"""The ``sync_status`` row that carries ``scan_coverage`` (the stream whose job runs the scan)."""
MEANING: Final = (
    "history complete = never_read_by_stream is 0 for the stream that holds the rows "
    "(subscription_transactions for core.transactions, customer_events for core.revenue_events, "
    "subscriptions for core.subscriptions): every listed customer's history was read at least once. "
    "state fresh = subscribers_not_read_newest_scan is 0, judged with the age of newest_scan_at. "
    "details_read in one pull is that night's reads only, not the coverage."
)
TABLE_STREAMS: Final[Mapping[str, str | None]] = {
    "core.transactions": "subscription_transactions",
    "core.revenue_events": "customer_events",
    "core.subscriptions": "subscriptions",
    "core.customer_attributes": "customer_attributes",
}
"""The tables whose provenance quotes the coverage, and the stream whose figures each quotes."""
_STREAM_WORDS: Final = {
    "subscriptions": "subscriptions",
    "purchases": "purchases",
    "customer_attributes": "attributes",
    "subscription_transactions": "subscription transactions",
    "customer_events": "customer events",
}


@dataclass(frozen=True)
class ScanCoverage:
    """The coverage of one lake account's (or, merged, one connection's) REST scan."""

    customers_listed: int
    read_newest_scan: int
    read_at_least_once: int
    oldest_last_read_at: datetime | None
    newest_scan_at: datetime | None
    known_subscribers: int
    subscribers_not_read_newest_scan: int
    read_at_least_once_by_stream: Mapping[str, int] = field(default_factory=dict)

    @property
    def never_read(self) -> int:
        return self.customers_listed - self.read_at_least_once

    @property
    def never_read_by_stream(self) -> dict[str, int]:
        return {s: self.customers_listed - n for s, n in self.read_at_least_once_by_stream.items()}

    def as_dict(self) -> dict[str, Any]:
        return {
            "customers_listed": self.customers_listed,
            "read_newest_scan": self.read_newest_scan,
            "read_at_least_once": self.read_at_least_once,
            "never_read": self.never_read,
            "read_at_least_once_by_stream": dict(sorted(self.read_at_least_once_by_stream.items())),
            "never_read_by_stream": dict(sorted(self.never_read_by_stream.items())),
            "known_subscribers": self.known_subscribers,
            "subscribers_not_read_newest_scan": self.subscribers_not_read_newest_scan,
            "oldest_last_read_at": _iso(self.oldest_last_read_at),
            "newest_scan_at": _iso(self.newest_scan_at),
            "meaning": MEANING,
        }

    def caveat_text(self, stream: str | None) -> str:
        """One line for a table's provenance (ADR-0042 footer): the figures of ``stream``, else the list's."""
        listed = self.customers_listed
        if stream is not None and stream in self.read_at_least_once_by_stream:
            read = self.read_at_least_once_by_stream[stream]
            what = f" with {_STREAM_WORDS.get(stream, stream)}"
        else:
            read, what = self.read_at_least_once, ""
        return (
            f"RevenueCat REST scan: {read} of {listed} listed customers read at least once{what}, "
            f"{listed - read} never read; the newest scan ({_iso(self.newest_scan_at)}) read "
            f"{self.read_newest_scan}; {self.subscribers_not_read_newest_scan} of {self.known_subscribers} "
            "known subscribers not read in it. Partial while any is never read; never estimate the rest."
        )


def merge(coverages: Sequence[ScanCoverage]) -> ScanCoverage | None:
    """Several lake accounts of one scope as one coverage (sums; oldest and newest times)."""
    if not coverages:
        return None
    if len(coverages) == 1:
        return coverages[0]
    oldest = [c.oldest_last_read_at for c in coverages if c.oldest_last_read_at is not None]
    newest = [c.newest_scan_at for c in coverages if c.newest_scan_at is not None]
    streams = sorted({s for c in coverages for s in c.read_at_least_once_by_stream})
    return ScanCoverage(
        sum(c.customers_listed for c in coverages),
        sum(c.read_newest_scan for c in coverages),
        sum(c.read_at_least_once for c in coverages),
        min(oldest) if oldest else None,
        max(newest) if newest else None,
        sum(c.known_subscribers for c in coverages),
        sum(c.subscribers_not_read_newest_scan for c in coverages),
        {s: sum(c.read_at_least_once_by_stream.get(s, 0) for c in coverages) for s in streams},
    )


def _iso(moment: datetime | None) -> str | None:
    return None if moment is None else moment.strftime("%Y-%m-%dT%H:%M:%SZ")


def _view(stream: str) -> str:
    return f"raw.{SOURCE}__{stream}"


def coverage_sql(relations: Iterable[str]) -> str | None:
    """The one read-only query of a generation's coverage per lake account; ``None`` when the generation
    has no ``raw.published_pulls`` or ``customers`` view (nothing to count). Columns: account_id,
    newest_scan_ms, listed, read_newest, read_once, oldest_ms, subscribers, subscribers_unread, then one
    count per stream of ``coverage_streams(relations)``."""
    from mia.connectors.revenuecat.budget import READ_CONDITION  # connectors load lazily

    have = set(relations)
    if "raw.published_pulls" not in have or _view("customers") not in have:
        return None
    streams = coverage_streams(have)
    items = [(s, key) for s, key in ITEM_STREAMS if _view(s) in have]
    pulled = (
        "SELECT account_id, data_pull_id, max(pulled_at) AS read_at FROM raw.published_pulls "
        f"WHERE source = '{SOURCE}' AND stream = '{{stream}}' GROUP BY account_id, data_pull_id"
    )
    ctes = [
        "newest AS (SELECT account_id, arg_max(data_pull_id, pulled_at) AS holder, max(pulled_at) AS read_at "
        f"FROM raw.published_pulls WHERE source = '{SOURCE}' AND stream = 'customers' GROUP BY account_id)",
        f"pulled AS ({pulled.format(stream='customers')})",
        "listed AS (SELECT c.account_id, c.customer_id, bool_or(c.details_read IS TRUE) AS read_now "
        f"FROM {_view('customers')} c JOIN newest n ON c.account_id = n.account_id AND c.pull_id = n.holder "
        "GROUP BY c.account_id, c.customer_id)",
        "reads AS (SELECT c.account_id, c.customer_id, max(p.read_at) AS last_read "
        f"FROM {_view('customers')} c JOIN pulled p ON c.account_id = p.account_id "
        f"AND c.pull_id = p.data_pull_id WHERE c.{READ_CONDITION} GROUP BY c.account_id, c.customer_id)",
    ]
    item_selects = []
    for stream, key in items:
        ctes.append(f"pulled_{stream} AS ({pulled.format(stream=stream)})")
        item_selects.append(
            "SELECT account_id, customer_id, arg_max(has_item, read_at) AS has_item FROM ("
            "SELECT s.account_id, s.customer_id, max(p.read_at) AS read_at, "
            f"bool_or(s.{key} IS NOT NULL) AS has_item "
            f"FROM {_view(stream)} s JOIN pulled_{stream} p ON s.account_id = p.account_id "
            "AND s.pull_id = p.data_pull_id GROUP BY s.account_id, s.customer_id, s.pull_id) "
            "GROUP BY account_id, customer_id"
        )
    if item_selects:
        ctes.append(
            "subscribers AS (SELECT DISTINCT account_id, customer_id FROM ("
            + " UNION ALL ".join(item_selects)
            + ") WHERE has_item)"
        )
    else:
        ctes.append(
            "subscribers AS (SELECT NULL::VARCHAR AS account_id, NULL::VARCHAR AS customer_id LIMIT 0)"
        )
    joins = []
    counts = []
    for i, stream in enumerate(streams):
        ctes.append(f"in_{i} AS (SELECT DISTINCT account_id, customer_id FROM {_view(stream)})")
        joins.append(
            f"LEFT JOIN in_{i} ON in_{i}.account_id = l.account_id AND in_{i}.customer_id = l.customer_id"
        )
        counts.append(f"count(in_{i}.customer_id) AS by_{i}")
    select = [
        "n.account_id",
        "epoch_ms(any_value(n.read_at)) AS newest_scan_ms",
        "count(l.customer_id) AS listed",
        "count(l.customer_id) FILTER (WHERE l.read_now) AS read_newest",
        "count(r.customer_id) AS read_once",
        "epoch_ms(min(r.last_read)) AS oldest_ms",
        "count(k.customer_id) AS subscribers",
        "count(k.customer_id) FILTER (WHERE NOT l.read_now) AS subscribers_unread",
        *counts,
    ]
    return (
        "WITH "
        + ", ".join(ctes)
        + " SELECT "
        + ", ".join(select)
        + " FROM newest n LEFT JOIN listed l ON l.account_id = n.account_id "
        "LEFT JOIN reads r ON r.account_id = l.account_id AND r.customer_id = l.customer_id "
        "LEFT JOIN subscribers k ON k.account_id = l.account_id AND k.customer_id = l.customer_id "
        + " ".join(joins)
        + " GROUP BY n.account_id ORDER BY n.account_id"
    )


def coverage_streams(relations: Iterable[str]) -> tuple[str, ...]:
    """The per-customer streams the generation has a raw view of (declared streams always have one)."""
    have = set(relations)
    return tuple(s for s in PER_CUSTOMER_STREAMS if _view(s) in have)


def parse_rows(
    rows: Iterable[Sequence[Any]], streams: Sequence[str], ms: Any
) -> dict[tuple[str, str], ScanCoverage]:
    """The rows of ``coverage_sql`` per (source, lake account); ``ms`` turns epoch ms into a datetime."""
    out: dict[tuple[str, str], ScanCoverage] = {}
    for r in rows:
        out[(SOURCE, str(r[0]))] = ScanCoverage(
            customers_listed=int(r[2]),
            read_newest_scan=int(r[3]),
            read_at_least_once=int(r[4]),
            oldest_last_read_at=ms(r[5]),
            newest_scan_at=ms(r[1]),
            known_subscribers=int(r[6]),
            subscribers_not_read_newest_scan=int(r[7]),
            read_at_least_once_by_stream={s: int(r[8 + i]) for i, s in enumerate(streams)},
        )
    return out


def table_stream(table: str) -> tuple[bool, str | None]:
    """Whether ``table``'s provenance quotes the coverage, and the stream whose figures it quotes: the core
    tables of ``TABLE_STREAMS`` and the raw views of the scan's streams (the export, webhook and Charts views
    are not bounded by the scan and quote nothing)."""
    if table in TABLE_STREAMS:
        return True, TABLE_STREAMS[table]
    prefix = f"raw.{SOURCE}__"
    if table.startswith(prefix):
        stream = table.removeprefix(prefix).removesuffix("__current")
        if stream == STATUS_STREAM:
            return True, None
        if stream in PER_CUSTOMER_STREAMS:
            return True, stream
    return False, None
