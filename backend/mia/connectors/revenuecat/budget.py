# SPDX-License-Identifier: AGPL-3.0-only

"""The REST scan budget of a RevenueCat project (P4.21, ADR-0032, SP-03).

RevenueCat's customer list has no ``updated_since`` filter and every customer needs four requests
(subscriptions, purchases, attributes, events) plus one per App Store or Play Store subscription (its
transactions, P14.11), so a nightly full scan of a large project does not fit a night even at the declared
480 requests a minute (SP-03 measured three requests a customer: 100k customers took 10.5 h; four take
13.9 h). This module holds the parts of the bounded scan that do not talk to the network:

- **Pace** (``Pacer``): the scan keeps ``IN_FLIGHT`` (three) requests open and starts them no closer than
  ``1 / requests_per_second`` apart, so it reaches the declared pace at the measured round trip
  (0.35 s) and never exceeds it in any one-second window.
- **Plan** (``plan_scan``): after the customer list is read, the estimate of a full scan at the declared
  pace (``ceil(n/100) + 4n + s + 2`` requests, ``s`` the App Store and Play Store subscriptions the last
  reads found) decides the mode. Up to ``BUDGET_SECONDS`` (6 h, about 43,000 customers without
  subscriptions) every customer is read; above it the scan is **bounded**, and the subscriptions' transactions
  calls come off the night's per-customer reads.
- **Refresh bound** (``refresh_days``, P4.24): a bounded night reads at most ``read_limit`` customers, so
  every customer can be read again only within ``ceil(customers / read_limit)`` nights, never fewer than
  ``REREAD_DAYS`` (14). 1,000,000 customers at 8 a second leave 40,699 reads a night: 25 days, not 14. A
  project whose list and catalog alone fill the budget has no bound (``None``), and the card says so.
- **Selection** (``select_customers``): a bounded scan reads, in this order and up to the requests left in
  the budget, the known subscribers (customers whose last complete read had a subscription or purchase,
  P14.10: a store renewal, expiry or billing retry does not move ``last_seen_at``, so only a nightly read
  keeps their state at most a day old), customers whose last complete read is the refresh bound or more
  days old, customers never read, customers whose ``last_seen_at`` moved since their last complete read, and
  the night's rolling share (the oldest of the rest, as many as spread their coming deadlines evenly over
  the nights left), so every customer is read again within the bound while the subscribers and the new and
  moving customers fit the budget. A customer who becomes a subscriber is caught by the never-read or the
  ``last_seen_at`` tier, because a purchase is SDK activity.
- **History** (``read_history``): the last complete read of every customer comes from the lake itself: the
  newest ``customers`` pull whose row has ``details_read`` true (a pull written before P4.21 has no such
  column: its full scan read every customer). ``has_items`` comes from the ``subscriptions`` and
  ``purchases`` pulls: true when the newest pull holding the customer (an item or a marker row) has an item;
  ``store_subscriptions`` counts the App Store and Play Store subscriptions of the newest ``subscriptions``
  pull holding the customer (each costs one transactions request, P14.11).

Nothing here computes a business metric (U-01): the estimate is a request count over the declared pace.
"""

import asyncio
import math
import time
from collections.abc import Awaitable, Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import date, datetime
from pathlib import Path
from typing import Any, Final

import pyarrow.parquet as pq

from mia.lake.manifest import LakeIndex
from mia.lake.replacement import data_pull_id

IN_FLIGHT: Final = 3
"""Requests a scan keeps open: three reach 8 a second at the measured 0.35 s round trip (SP-03)."""
BUDGET_SECONDS: Final = 6 * 3600
"""A nightly scan whose full-scan estimate at the declared pace exceeds this is bounded (ADR-0032)."""
REREAD_DAYS: Final = 14
"""The shortest refresh bound: a bounded scan re-reads every customer within ``refresh_days`` (>= 14)."""
READ_CONDITION: Final = "details_read IS DISTINCT FROM false"
"""The SQL form of the rule ``read_history`` counts a customers row by: read unless ``details_read`` is false
(true, or NULL / no such column in a full scan from before P4.21). ``mia.mcp.scan_coverage`` counts the
coverage it serves in ``sync_status`` and provenance with it (P15.11), so the agent and the scan budget agree
on which customers were read."""
PAGE_LIMIT: Final = 100
REQUESTS_PER_CUSTOMER: Final = 4
"""Subscriptions, purchases, attributes and events (P14.11); each App Store or Play Store subscription adds
one transactions request."""
TRANSACTION_STORES: Final = frozenset({"app_store", "play_store"})
"""Stores whose subscriptions RevenueCat's transactions endpoint covers (P14.11); a subscription of another
store (Stripe, RevenueCat Billing, Paddle) is not asked."""
FIXED_REQUESTS: Final = 2
"""The apps and products lists (one page each in the estimate)."""
UNPACED_RPS: Final = 1000.0
"""A client policy at or above this rate is a fake transport's: the scan does not pace it."""

Monotonic = Callable[[], float]
Sleep = Callable[[float], Awaitable[None]]


def full_scan_requests(customers: int, store_subscriptions: int = 0) -> int:
    """Requests of a full scan when every per-customer list fits one page (SP-03 model), with one
    transactions request per App Store or Play Store subscription (P14.11)."""
    return (
        max(1, math.ceil(customers / PAGE_LIMIT))
        + REQUESTS_PER_CUSTOMER * customers
        + store_subscriptions
        + FIXED_REQUESTS
    )


def estimate_seconds(customers: int, requests_per_second: float, store_subscriptions: int = 0) -> float:
    """Wall time of a full scan at the declared pace (the floor: three in flight reach it)."""
    return full_scan_requests(customers, store_subscriptions) / requests_per_second


def duration_text(seconds: float) -> str:
    """``about 20.5 hours`` / ``about 35 minutes`` / ``under a minute``."""
    if seconds < 60:
        return "under a minute"
    if seconds < 3600:
        return f"about {round(seconds / 60)} minutes"
    return f"about {seconds / 3600:.1f} hours"


def budget_customers(requests_per_second: float) -> int:
    """The largest project a full scan reads within ``BUDGET_SECONDS`` at the declared pace."""
    n = int(BUDGET_SECONDS * requests_per_second // (REQUESTS_PER_CUSTOMER + 1))
    while estimate_seconds(n + 1, requests_per_second) <= BUDGET_SECONDS:
        n += 1
    while n > 0 and estimate_seconds(n, requests_per_second) > BUDGET_SECONDS:
        n -= 1
    return n


def refresh_days(customers: int, read_limit: int) -> int | None:
    """Nights a bounded scan needs to read every customer again: ``ceil(customers / read_limit)``, at least
    ``REREAD_DAYS``; ``None`` when the budget leaves no per-customer read at all (no bound is reachable)."""
    if read_limit <= 0:
        return None
    return max(REREAD_DAYS, math.ceil(customers / read_limit))


@dataclass(frozen=True)
class ScanPlan:
    """How one night's scan of a project reads its customers."""

    customers: int
    """Customers in the list read tonight."""
    estimated_seconds: float
    """A full scan of them at the declared pace."""
    bounded: bool
    """True when the estimate exceeds ``BUDGET_SECONDS``: per-customer reads go to the selection only."""
    read_limit: int
    """The most customers the per-customer reads may cover tonight (all of them when not bounded)."""

    subscribers: int = 0
    """Known subscribers in the history (``CustomerRead.has_items``): a bounded night reads them first."""

    @property
    def subscribers_over_limit(self) -> bool:
        """True when the known subscribers alone exceed tonight's read limit (the card and log warn)."""
        return self.bounded and self.subscribers > self.read_limit

    @property
    def refresh_days(self) -> int | None:
        """The re-read bound of a bounded scan (``refresh_days``); ``None`` when no bound is reachable."""
        return refresh_days(self.customers, self.read_limit)

    def card_text(self, requests_per_second: float) -> str:
        """The source card's sentence: the estimate and, for a large project, the export and webhook paths."""
        took = duration_text(self.estimated_seconds)
        text = f"{self.customers:,} customers: a full nightly scan takes {took} at RevenueCat's rate limit."
        if not self.bounded:
            return text
        text += " " + bounded_advice(requests_per_second, self.refresh_days)
        if self.subscribers_over_limit:
            text += " " + subscribers_warning(self.subscribers, self.read_limit)
        return text


def subscribers_warning(subscribers: int, read_limit: int) -> str:
    """The warning when the known subscribers alone exceed a bounded night's read limit (P14.10)."""
    return (
        f"Warning: {subscribers:,} customers with a subscription or purchase exceed the {read_limit:,} "
        f"customers a night can read, so some subscribers are read less often than every night; connect the "
        f"Scheduled Data Exports bucket and the webhook."
    )


def bounded_advice(requests_per_second: float, days: int | None, *, at_least: bool = False) -> str:
    """The bounded-scan advice with the plan's refresh bound ``days`` (``None``: no bound is reachable);
    ``at_least`` when the bound comes from a partial customer count (a longer list needs more days)."""
    head = (
        f"Above {BUDGET_SECONDS // 3600} hours (about {budget_customers(requests_per_second):,} customers) "
        f"MIA reads the customer list every night but re-reads only every known subscriber (a customer whose "
        f"last read had a subscription or purchase), new customers, recently seen customers and a rolling "
        f"slice"
    )
    if days is None:
        bound = (
            ", but at this size the customer list alone fills the nightly budget, so no customer details are "
            "re-read and no refresh bound can be met."
        )
    elif at_least:
        bound = f", so every customer is re-read within {days} days or more (a longer list needs more days)."
    else:
        bound = f", so every customer is re-read within {days} days while new and recently seen ones fit."
    return (
        head + bound + " Connect the Scheduled Data Exports bucket (transactions) and the webhook "
        "(subscription events) for the changes in between."
    )


def plan_scan(customers: int, requests_per_second: float, *, store_subscriptions: int = 0) -> ScanPlan:
    """Full scan within the budget, else a bounded one capped at the requests the budget leaves.

    ``store_subscriptions`` are the App Store and Play Store subscriptions the last reads found: a bounded
    night reads the known subscribers first, so their transactions requests come off the budget before the
    per-customer reads are counted (P14.11).
    """
    seconds = estimate_seconds(customers, requests_per_second, store_subscriptions)
    if seconds <= BUDGET_SECONDS:
        return ScanPlan(customers, seconds, bounded=False, read_limit=customers)
    left = (
        BUDGET_SECONDS * requests_per_second
        - max(1, math.ceil(customers / PAGE_LIMIT))
        - FIXED_REQUESTS
        - store_subscriptions
    )
    limit = max(0, int(left // REQUESTS_PER_CUSTOMER))
    return ScanPlan(customers, seconds, bounded=True, read_limit=min(customers, limit))


# --- selection ----------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class CustomerRead:
    """A customer's last complete read: its ``last_seen_at`` then and when the read was published."""

    last_seen_at: datetime | None
    read_at: datetime
    has_items: bool = False
    """The read returned at least one subscription or purchase: a known subscriber, read every night."""
    store_subscriptions: int = 0
    """App Store and Play Store subscriptions of the read: one transactions request each (P14.11)."""


def select_customers(
    customers: Sequence[Mapping[str, Any]],
    history: Mapping[str, CustomerRead],
    today: date,
    limit: int,
    *,
    days: int = REREAD_DAYS,
) -> list[str]:
    """The customer ids a bounded scan reads tonight, at most ``limit``, in priority order.

    ``days`` is the plan's refresh bound (``ScanPlan.refresh_days``).

    0. known subscribers: the last complete read had a subscription or purchase (``has_items``; oldest read
       first), every night (P14.10), capped at ``limit`` like every tier;
    1. overdue: last complete read ``days`` or more days ago (oldest first), so the bound holds;
    2. never read (list order);
    3. ``last_seen_at`` differs from the value at the last complete read (oldest read first);
    4. the rolling share: the oldest of the rest, as many as ``rolling_share`` says spread their deadlines
       evenly over the nights left (T-04: the same input gives the same ids).
    """
    subscribers: list[tuple[Any, ...]] = []
    overdue: list[tuple[Any, ...]] = []
    never: list[tuple[Any, ...]] = []
    moved: list[tuple[Any, ...]] = []
    rest: list[tuple[datetime, str]] = []
    for position, customer in enumerate(customers):
        cid = str(customer["customer_id"])
        prev = history.get(cid)
        if prev is None:
            never.append((position, cid))
            continue
        order = (prev.read_at, cid)
        if prev.has_items:
            subscribers.append(order)
        elif (today - prev.read_at.date()).days >= days:
            overdue.append(order)
        elif customer.get("last_seen_at") != prev.last_seen_at:
            moved.append(order)
        else:
            rest.append(order)
    chosen: list[str] = []
    seen: set[str] = set()
    for tier in (subscribers, overdue, never, moved):
        for entry in sorted(tier):
            cid = entry[-1]
            if cid in seen:
                continue
            if len(chosen) >= limit:
                return chosen
            seen.add(cid)
            chosen.append(cid)
    rest.sort()
    share = min(limit - len(chosen), rolling_share([at for at, _cid in rest], today, limit, days))
    chosen += [cid for _at, cid in rest[:share]]
    return chosen


def rolling_share(read_at: Sequence[datetime], today: date, limit: int, days: int) -> int:
    """How many of the customers last read at ``read_at`` (not overdue, not picked otherwise) tonight reads.

    A customer last read ``age`` days ago falls due (the overdue tier) ``days - age`` nights from now. If
    ``due(j)`` customers fall due within the next ``j`` nights, tonight reads the oldest
    ``max over j of ceil(due(j) / (j + 1))``: their re-reads spread evenly over tonight and those ``j``
    nights, and never fewer than ``due(j) - j * limit``, the most the coming nights can still absorb.
    Reading ahead of the deadline this way keeps every customer within the bound whenever ``limit`` reads a
    night can (P4 review r1: a hash slice per night is uneven, so a large slice left customers behind on
    the deadline night while small ones left reads unused).
    """
    due = [0] * days
    for at in read_at:
        offset = days - (today - at.date()).days
        if offset < days:  # read today: due only after the nights counted here
            due[max(offset, 1)] += 1
    share, total = 0, 0
    for nights in range(1, days):
        total += due[nights]
        share = max(share, -(-total // (nights + 1)), total - nights * limit)
    return share


# --- history from the lake ----------------------------------------------------------------------------------


def read_history(lake: Path, source: str, project_id: str) -> dict[str, CustomerRead]:
    """Every customer's last complete read, from the published ``customers`` pulls of ``project_id``.

    A row counts when its ``details_read`` is true or NULL, or when its file has no such column (a full scan
    from before P4.21). The connector always writes the flag as true or false, so NULL only comes from such a
    legacy row after compaction merged its file with a newer one and promoted the schema (P4.26): the history
    is the same before and after compaction. An ``unchanged`` pull counts with its own ``pulled_at`` for the
    rows of its ``same_as``. ``has_items`` is true when the newest ``subscriptions`` or ``purchases`` pull
    holding the customer had a subscription or purchase for it, not only its marker row (P14.10).
    """
    index = LakeIndex.read(lake)
    records, published = _published(index, source, "customers", project_id)
    if not records:
        return {}
    history: dict[str, CustomerRead] = {}
    for path in _paths(index, records, source, "customers", project_id):
        _merge(history, (lake / path), published)
    has_items: set[str] = set()
    store_subscriptions: dict[str, int] = {}
    for stream, item_key in ITEM_STREAMS:
        newest: dict[str, tuple[datetime, bool, int]] = {}
        stream_records, stream_published = _published(index, source, stream, project_id)
        for path in _paths(index, stream_records, source, stream, project_id):
            _merge_items(newest, lake / path, item_key, stream_published)
        has_items |= {cid for cid, (_at, has, _stores) in newest.items() if has}
        if stream == "subscriptions":
            store_subscriptions = {cid: n for cid, (_at, _has, n) in newest.items() if n}
    for cid in history.keys() & (has_items | store_subscriptions.keys()):
        history[cid] = replace(
            history[cid], has_items=cid in has_items, store_subscriptions=store_subscriptions.get(cid, 0)
        )
    return history


ITEM_STREAMS: Final = (("subscriptions", "subscription_id"), ("purchases", "purchase_id"))
"""The per-customer streams whose non-marker rows make a customer a known subscriber (P14.10)."""


def _published(
    index: LakeIndex, source: str, stream: str, project_id: str
) -> tuple[list[Any], dict[str, datetime]]:
    """The complete pulls of the stream and when each data pull was last published (``unchanged`` pulls
    count with their own ``pulled_at`` for the rows of their ``same_as``)."""
    records = [
        r
        for r in index.pulls
        if r.complete and r.source == source and r.stream == stream and r.account_id == project_id
    ]
    published: dict[str, datetime] = {}
    for r in records:
        holder = data_pull_id(r)
        published[holder] = max(published.get(holder, r.pulled_at), r.pulled_at)
    return records, published


def _paths(index: LakeIndex, records: Sequence[Any], source: str, stream: str, project_id: str) -> list[str]:
    """The live files of ``records`` plus the compacted files of the stream (sorted)."""
    paths = {f.path for r in records for f in index.live_pull_files(r)}
    paths |= {
        c.file.path
        for c in index.live_compactions()
        if (c.source, c.stream, c.account_id) == (source, stream, project_id)
    }
    return sorted(paths)


def _merge_items(
    newest: dict[str, tuple[datetime, bool, int]],
    path: Path,
    item_key: str,
    published: Mapping[str, datetime],
) -> None:
    """Per customer, the newest published pull holding a row of it, whether that pull had an item and how
    many of its items are App Store or Play Store subscriptions (a ``store`` column of that value).

    A marker row (``item_key`` empty) is a full read without items. A legacy pull (before P4.21) has no
    marker rows, so a customer without items there keeps an older pull's answer until its next read writes a
    marker: at worst one extra nightly read.
    """
    table = pq.read_table(path, columns=["customer_id", item_key, "pull_id", "store"])
    for cid, item, pid, store in zip(
        table.column("customer_id").to_pylist(),
        table.column(item_key).to_pylist(),
        table.column("pull_id").to_pylist(),
        table.column("store").to_pylist(),
        strict=True,
    ):
        at = published.get(str(pid))
        if at is None or cid is None:
            continue
        key = str(cid)
        stores = int(item is not None and store in TRANSACTION_STORES)
        prev = newest.get(key)
        if prev is None or at > prev[0]:
            newest[key] = (at, item is not None, stores)
        elif at == prev[0]:
            newest[key] = (at, prev[1] or item is not None, prev[2] + stores)


def _merge(history: dict[str, CustomerRead], path: Path, published: Mapping[str, datetime]) -> None:
    names = set(pq.read_schema(path).names)
    flagged = "details_read" in names
    columns = ["customer_id", "last_seen_at", "pull_id"] + (["details_read"] if flagged else [])
    table = pq.read_table(path, columns=columns)
    flags: Iterable[Any] = table.column("details_read").to_pylist() if flagged else [True] * table.num_rows
    for cid, seen, pid, read in zip(
        table.column("customer_id").to_pylist(),
        table.column("last_seen_at").to_pylist(),
        table.column("pull_id").to_pylist(),
        flags,
        strict=True,
    ):
        at = published.get(str(pid))
        if read is False or at is None or cid is None:  # NULL: a legacy full-scan row (see read_history)
            continue
        prev = history.get(str(cid))
        if prev is None or at > prev.read_at:
            history[str(cid)] = CustomerRead(last_seen_at=seen, read_at=at)


# --- pace ---------------------------------------------------------------------------------------------------


class Pacer:
    """Starts requests no closer than ``1 / requests_per_second`` apart (shared by the scan's workers).

    The reservation has no await in between, so concurrent workers cannot take the same slot; any one-second
    window therefore holds at most ``requests_per_second`` starts. A rate at or above ``UNPACED_RPS`` (a fake
    transport) is not paced at all.
    """

    def __init__(
        self,
        requests_per_second: float,
        *,
        clock: Monotonic = time.monotonic,
        sleep: Sleep = asyncio.sleep,
    ) -> None:
        self.interval = 0.0 if requests_per_second >= UNPACED_RPS else 1.0 / requests_per_second
        self._clock = clock
        self._sleep = sleep
        self._next = -math.inf

    async def wait(self) -> None:
        if self.interval == 0.0:
            return
        now = self._clock()
        slot = max(now, self._next)
        self._next = slot + self.interval
        if slot > now:
            await self._sleep(slot - now)
