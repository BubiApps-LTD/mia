# SPDX-License-Identifier: AGPL-3.0-only

"""The REST scan budget of a RevenueCat project (P4.21, ADR-0032, SP-03).

RevenueCat's customer list has no ``updated_since`` filter and every customer needs three requests
(subscriptions, purchases, attributes), so a nightly full scan of a large project does not fit a night even
at the declared 480 requests a minute (SP-03: 100k customers take 10.5 h). This module holds the parts of
the bounded scan that do not talk to the network:

- **Pace** (``Pacer``): the scan keeps ``IN_FLIGHT`` (three) requests open and starts them no closer than
  ``1 / requests_per_second`` apart, so it reaches the declared pace at the measured round trip
  (0.35 s) and never exceeds it in any one-second window.
- **Plan** (``plan_scan``): after the customer list is read, the estimate of a full scan at the declared
  pace (``ceil(n/100) + 3n + 2`` requests) decides the mode. Up to ``BUDGET_SECONDS`` (6 h, about 57,000
  customers) every customer is read; above it the scan is **bounded**.
- **Refresh bound** (``refresh_days``, P4.24): a bounded night reads at most ``read_limit`` customers, so
  every customer can be read again only within ``ceil(customers / read_limit)`` nights, never fewer than
  ``REREAD_DAYS`` (14). 1,000,000 customers at 8 a second leave 54,266 reads a night: 19 days, not 14. A
  project whose list and catalog alone fill the budget has no bound (``None``), and the card says so.
- **Selection** (``select_customers``): a bounded scan reads, in this order and up to the requests left in
  the budget, customers whose last complete read is the refresh bound or more days old, customers never
  read, customers whose ``last_seen_at`` moved since their last complete read, and the night's rolling share
  (the oldest of the rest, as many as spread their coming deadlines evenly over the nights left), so every
  customer is read again within the bound while the new and moving customers fit the budget.
- **History** (``read_history``): the last complete read of every customer comes from the lake itself: the
  newest ``customers`` pull whose row has ``details_read`` true (a pull written before P4.21 has no such
  column: its full scan read every customer).

Nothing here computes a business metric (U-01): the estimate is a request count over the declared pace.
"""

import asyncio
import math
import time
from collections.abc import Awaitable, Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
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
PAGE_LIMIT: Final = 100
REQUESTS_PER_CUSTOMER: Final = 3
FIXED_REQUESTS: Final = 2
"""The apps and products lists (one page each in the estimate)."""
UNPACED_RPS: Final = 1000.0
"""A client policy at or above this rate is a fake transport's: the scan does not pace it."""

Monotonic = Callable[[], float]
Sleep = Callable[[float], Awaitable[None]]


def full_scan_requests(customers: int) -> int:
    """Requests of a full scan when every per-customer list fits one page (SP-03 model)."""
    return max(1, math.ceil(customers / PAGE_LIMIT)) + REQUESTS_PER_CUSTOMER * customers + FIXED_REQUESTS


def estimate_seconds(customers: int, requests_per_second: float) -> float:
    """Wall time of a full scan at the declared pace (the floor: three in flight reach it)."""
    return full_scan_requests(customers) / requests_per_second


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
        return text + " " + bounded_advice(requests_per_second, self.refresh_days)


def bounded_advice(requests_per_second: float, days: int | None, *, at_least: bool = False) -> str:
    """The bounded-scan advice with the plan's refresh bound ``days`` (``None``: no bound is reachable);
    ``at_least`` when the bound comes from a partial customer count (a longer list needs more days)."""
    head = (
        f"Above {BUDGET_SECONDS // 3600} hours (about {budget_customers(requests_per_second):,} customers) "
        f"MIA reads the customer list every night but re-reads only new customers, recently seen customers "
        f"and a rolling slice"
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


def plan_scan(customers: int, requests_per_second: float) -> ScanPlan:
    """Full scan within the budget, else a bounded one capped at the requests the budget leaves."""
    seconds = estimate_seconds(customers, requests_per_second)
    if seconds <= BUDGET_SECONDS:
        return ScanPlan(customers, seconds, bounded=False, read_limit=customers)
    left = BUDGET_SECONDS * requests_per_second - max(1, math.ceil(customers / PAGE_LIMIT)) - FIXED_REQUESTS
    limit = max(0, int(left // REQUESTS_PER_CUSTOMER))
    return ScanPlan(customers, seconds, bounded=True, read_limit=min(customers, limit))


# --- selection ----------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class CustomerRead:
    """A customer's last complete read: its ``last_seen_at`` then and when the read was published."""

    last_seen_at: datetime | None
    read_at: datetime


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

    1. overdue: last complete read ``days`` or more days ago (oldest first), so the bound holds;
    2. never read (list order);
    3. ``last_seen_at`` differs from the value at the last complete read (oldest read first);
    4. the rolling share: the oldest of the rest, as many as ``rolling_share`` says spread their deadlines
       evenly over the nights left (T-04: the same input gives the same ids).
    """
    tiers: list[list[tuple[Any, ...]]] = [[], [], []]
    rest: list[tuple[datetime, str]] = []
    for position, customer in enumerate(customers):
        cid = str(customer["customer_id"])
        prev = history.get(cid)
        if prev is None:
            tiers[1].append((position, cid))
            continue
        order = (prev.read_at, cid)
        if (today - prev.read_at.date()).days >= days:
            tiers[0].append(order)
        elif customer.get("last_seen_at") != prev.last_seen_at:
            tiers[2].append(order)
        else:
            rest.append(order)
    chosen: list[str] = []
    seen: set[str] = set()
    for tier in tiers:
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
    rows of its ``same_as``.
    """
    index = LakeIndex.read(lake)
    records = [
        r
        for r in index.pulls
        if r.complete and r.source == source and r.stream == "customers" and r.account_id == project_id
    ]
    if not records:
        return {}
    published: dict[str, datetime] = {}
    for r in records:
        holder = data_pull_id(r)
        published[holder] = max(published.get(holder, r.pulled_at), r.pulled_at)
    paths = {f.path for r in records for f in index.live_pull_files(r)}
    paths |= {
        c.file.path
        for c in index.live_compactions()
        if (c.source, c.stream, c.account_id) == (source, "customers", project_id)
    }
    history: dict[str, CustomerRead] = {}
    for path in sorted(paths):
        _merge(history, (lake / path), published)
    return history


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
