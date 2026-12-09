# SPDX-License-Identifier: AGPL-3.0-only

"""P4.21: the RevenueCat REST scan within budget for large projects (SP-03, ADR-0032).

- **Pace:** with a fake clock and the measured 0.348 s round trip, the scan keeps three requests in flight,
  reaches the declared 8 a second and never starts more than 8 in any one-second window.
- **Plan:** a full scan whose estimate at the declared pace exceeds 6 hours is bounded; the card text
  names the estimate and recommends the export and webhook paths.
- **Selection:** a bounded scan reads new customers and customers whose ``last_seen_at`` moved the same
  night, and every customer again within ``REREAD_DAYS``, never more than the budget's limit.
- **Refresh bound (P4.24):** the re-read bound is ``max(14, ceil(customers / read_limit))`` nights: 1M
  customers at 8 a second report at least 19 days (not 14) in the plan, the card and the connection test,
  and a scan run night after night on a fake clock re-reads every customer within that bound.
- **Replacement (V-02):** the per-customer streams are ``replace_scope`` by account x customer: the
  customer's newest complete read is its state, a read without items replaces older rows through its marker
  row, and a failed read publishes nothing for that customer (its previous read stays in ``core``).
"""

import asyncio
import copy
import heapq
import json
from collections.abc import Callable, Coroutine, Mapping
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import duckdb
import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from mia.connectors.base import HttpClient, Request, Response, http, make_client
from mia.connectors.base.ratelimit import RequestBucket
from mia.connectors.revenuecat import RevenueCatConnector, budget
from mia.connectors.revenuecat import connector as rc
from mia.connectors.revenuecat.budget import (
    BUDGET_SECONDS,
    IN_FLIGHT,
    REREAD_DAYS,
    CustomerRead,
    ScanPlan,
    plan_scan,
    read_history,
    select_customers,
)
from mia.connectors.revenuecat.fake import FakeProject, FakeRevenueCatApi
from mia.lake.compaction import Compactor
from mia.lake.replacement import resolve
from mia.lake.writer import LakeWriter, PullMeta
from mia.state.projects import Binding, Connection, Project, ProjectSnapshot
from mia.warehouse.catalog import catalog_dir, load_catalog
from mia.warehouse.graph import load_models, models_dir
from tests._versions_oracle import rebuild_checked

CREDENTIAL = {"secret_key": "sk_budget_not_a_real_key"}
PROJECT = "projbudget"
RTT = 0.348  # SP-03: mean per-customer round trip of the pilot project
RPS = 8.0


def _ms(at: datetime) -> int:
    return int(at.timestamp() * 1000)


def project(customers: int, *, seen: datetime | None = None) -> FakeProject:
    p = FakeProject(PROJECT, "Budget")
    p.apps = [{"object": "app", "id": "appb", "name": "B", "type": "app_store", "project_id": PROJECT}]
    p.products = [{"object": "product", "id": "prodb", "store_identifier": "b", "type": "subscription"}]
    at = seen or datetime(2026, 11, 1, tzinfo=UTC)
    for i in range(customers):
        cid = f"c{i:05d}"
        p.customers.append({"object": "customer", "id": cid, "last_seen_at": _ms(at)})
    return p


# --- pace -------------------------------------------------------------------------------------------------


class VirtualTime:
    """A discrete-event clock: ``sleep`` parks the caller until ``run`` advances time to its wake-up."""

    def __init__(self) -> None:
        self.now = 0.0
        self._heap: list[tuple[float, int, asyncio.Future[None]]] = []
        self._seq = 0

    def clock(self) -> float:
        return self.now

    async def sleep(self, seconds: float) -> None:
        fut: asyncio.Future[None] = asyncio.get_running_loop().create_future()
        heapq.heappush(self._heap, (self.now + max(0.0, seconds), self._seq, fut))
        self._seq += 1
        await fut

    async def run(self, coro: Coroutine[Any, Any, Any]) -> Any:
        task = asyncio.ensure_future(coro)
        while not task.done():
            for _ in range(50):  # let every runnable task reach its next sleep
                await asyncio.sleep(0)
            if task.done():
                break
            assert self._heap, "deadlock: nothing sleeps and the scan is not done"
            at, _seq, fut = heapq.heappop(self._heap)
            self.now = max(self.now, at)
            fut.set_result(None)
        return task.result()


class SlowApi:
    """The fake API behind a fixed round trip; records each request's start and the requests in flight."""

    def __init__(self, api: FakeRevenueCatApi, vt: VirtualTime) -> None:
        self.api, self.vt = api, vt
        self.starts: list[tuple[float, str]] = []
        self.open = 0
        self.max_open = 0

    async def __call__(self, request: Request) -> Response:
        self.starts.append((self.vt.now, request.url))
        self.open += 1
        self.max_open = max(self.max_open, self.open)
        try:
            await self.vt.sleep(RTT)
            return await self.api(request)
        finally:
            self.open -= 1


def paced_client(connector: RevenueCatConnector, transport: Any, vt: VirtualTime) -> HttpClient:
    policy = connector.rate_limit
    bucket = RequestBucket(policy, clock=vt.clock, sleep=vt.sleep)
    return HttpClient(connector.egress_domains, transport, rate_limit=policy, bucket=bucket, sleep=vt.sleep)


def test_the_scan_keeps_three_requests_in_flight_at_the_declared_pace() -> None:
    vt = VirtualTime()
    slow = SlowApi(FakeRevenueCatApi([project(250)], page_size=100), vt)
    connector = RevenueCatConnector(CREDENTIAL, transport=slow, monotonic=vt.clock, sleep=vt.sleep)
    assert connector.rate_limit.requests_per_second == RPS
    result = asyncio.run(vt.run(connector.scan_project(paced_client(connector, slow, vt), PROJECT)))
    assert len(result.snapshot["customers"]) == 250
    assert result.read == {f"c{i:05d}" for i in range(250)}
    assert len(slow.starts) == budget.full_scan_requests(250)  # 3 list pages + 1,000 + apps + products

    times = [t for t, _url in slow.starts]
    assert slow.max_open == IN_FLIGHT
    # never above the declared pace: at most 8 starts in any one-second window
    for i, t in enumerate(times):
        assert sum(1 for u in times[i:] if u < t + 1.0 - 1e-9) <= RPS
    # and it reaches it: the per-customer reads run at 8 a second, not at one round trip a request
    detail = [
        t
        for t, url in slow.starts
        if url.split("?")[0].endswith(("/subscriptions", "/purchases", "/attributes", "/events"))
    ]
    rate = (len(detail) - 1) / (detail[-1] - detail[0])
    assert rate == pytest.approx(RPS, rel=0.01)
    assert rate > 1 / RTT * 2.5  # one at a time would be 2.9 a second


class FailsOnce(SlowApi):
    """``SlowApi`` whose request number ``fail_at`` answers HTTP 503 once (a transient error)."""

    def __init__(self, api: FakeRevenueCatApi, vt: VirtualTime, fail_at: int) -> None:
        super().__init__(api, vt)
        self.fail_at = fail_at

    async def __call__(self, request: Request) -> Response:
        if len(self.starts) + 1 == self.fail_at:
            self.starts.append((self.vt.now, request.url))
            await self.vt.sleep(RTT)
            return Response(503, b"{}", {"Content-Type": "application/json"})
        return await super().__call__(request)


def test_a_retried_request_is_paced_like_the_first_attempt(monkeypatch: pytest.MonkeyPatch) -> None:
    # P4 review r1: the pacer ran once per request around client.get, but the client retries a 503 inside
    # get; with a short backoff the retry went out between paced starts and nine requests fell in one second.
    monkeypatch.setattr(http, "backoff_delay", lambda _rule, _tries: timedelta(seconds=0.01))
    vt = VirtualTime()
    slow = FailsOnce(FakeRevenueCatApi([project(60)], page_size=100), vt, fail_at=30)
    connector = RevenueCatConnector(CREDENTIAL, transport=slow, monotonic=vt.clock, sleep=vt.sleep)
    result = asyncio.run(vt.run(connector.scan_project(paced_client(connector, slow, vt), PROJECT)))
    assert result.read == {f"c{i:05d}" for i in range(60)}
    assert len(slow.starts) == budget.full_scan_requests(60) + 1  # the retry is a real request
    times = [t for t, _url in slow.starts]
    for i, t in enumerate(times):
        assert sum(1 for u in times[i:] if u < t + 1.0 - 1e-9) <= RPS


def test_a_fake_transport_is_not_paced() -> None:
    async def never(_seconds: float) -> None:
        pytest.fail("slept")

    pacer = budget.Pacer(1_000_000.0, sleep=never)
    asyncio.run(pacer.wait())
    assert pacer.interval == 0.0


# --- plan -------------------------------------------------------------------------------------------------


def test_the_plan_bounds_a_scan_whose_estimate_exceeds_six_hours() -> None:
    limit = budget.budget_customers(RPS)
    assert (
        43_000 <= limit <= 43_200
    )  # ADR-0032 as amended by P14.11: "about 43k customers" at 4 requests each
    assert budget.estimate_seconds(limit, RPS) <= BUDGET_SECONDS < budget.estimate_seconds(limit + 1, RPS)
    small = plan_scan(limit, RPS)
    assert not small.bounded
    assert small.read_limit == limit
    large = plan_scan(100_000, RPS)
    assert large.bounded
    # SP-03's 10.5 h at three requests a customer; P14.11 adds the events request
    assert large.estimated_seconds / 3600 == pytest.approx(13.9, abs=0.1)
    # the reads left in the budget after the list (1,000 pages) and the catalog (2 requests)
    assert large.read_limit == (BUDGET_SECONDS * 8 - 1_000 - 2) // 4
    pilot = plan_scan(196_000, RPS)
    assert pilot.bounded
    assert pilot.estimated_seconds / 3600 == pytest.approx(27.2, abs=0.1)

    text = large.card_text(RPS)
    assert "100,000 customers" in text
    assert "about 13.9 hours" in text
    assert "Scheduled Data Exports" in text
    assert "webhook" in text
    assert f"{REREAD_DAYS} days" in text
    assert "Scheduled Data Exports" not in small.card_text(RPS)


def test_the_refresh_bound_follows_the_nightly_read_limit() -> None:
    huge = plan_scan(1_000_000, RPS)
    assert huge.bounded
    assert huge.read_limit == 40_699  # (6 h x 8/s - 10,000 list pages - 2) // 4
    assert REREAD_DAYS * huge.read_limit < 1_000_000  # 14 nights cannot cover the list
    assert huge.refresh_days is not None
    assert huge.refresh_days >= 19
    assert (huge.refresh_days - 1) * huge.read_limit < 1_000_000 <= huge.refresh_days * huge.read_limit
    text = huge.card_text(RPS)
    assert f"re-read within {huge.refresh_days} days" in text
    assert "14 days" not in text
    # a project whose limit covers the list in 14 nights keeps the 14-day floor
    assert plan_scan(100_000, RPS).refresh_days == REREAD_DAYS
    assert budget.refresh_days(10, 5) == REREAD_DAYS
    # the list pages alone fill the budget: no bound is reachable, and the card says so
    none = plan_scan(20_000_000, RPS)
    assert none.read_limit == 0
    assert none.refresh_days is None
    assert "no refresh bound can be met" in none.card_text(RPS)
    assert "re-read within" not in none.card_text(RPS)
    # a partial count (the connection probe) gives a lower bound
    assert "within 19 days or more" in budget.bounded_advice(RPS, 19, at_least=True)


async def test_a_bounded_scan_rereads_every_customer_within_the_refresh_bound_on_a_fake_clock(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The 1M-at-8/s ratio scaled down: at 0.02 requests a second, 2,600 customers leave 101 reads a night."""
    slow = 0.02
    monkeypatch.setattr(rc, "plan_scan", lambda n, rps: plan_scan(n, slow))
    p = project(2_600)
    ids = [str(c["id"]) for c in p.customers]
    plan = plan_scan(len(ids), slow)
    assert plan.read_limit == 101
    days = plan.refresh_days
    assert days is not None
    assert days >= 19  # 14 nights x 101 reads cover only 1,414 of the 2,600 customers
    api = FakeRevenueCatApi([p], page_size=100)
    day = [date(2026, 11, 1)]
    history: dict[str, CustomerRead] = {}
    last_read: dict[str, date] = {}
    for night in range(3 * days):
        day[0] = date(2026, 11, 1) + timedelta(days=night)
        connector = RevenueCatConnector(
            CREDENTIAL, transport=api, now=lambda: datetime.combine(day[0], datetime.min.time(), UTC)
        )
        result = await connector.scan_project(
            make_client(connector.egress_domains, api), PROJECT, history=lambda: history
        )
        assert result.plan.refresh_days == days
        assert len(result.read) <= plan.read_limit
        at = datetime.combine(day[0], datetime.min.time(), UTC) + timedelta(hours=3)
        for cid in result.read:
            history[cid] = CustomerRead(datetime(2026, 11, 1, tzinfo=UTC), at)
            last_read[cid] = day[0]
        if night >= days - 1:  # the first cycle is over: every customer has a read within the bound
            assert set(last_read) == set(ids)
            assert all((day[0] - read).days < days for read in last_read.values())


async def test_the_connection_test_shows_the_estimate_and_recommends_the_export_for_a_large_project() -> None:
    small = await RevenueCatConnector(
        transport=FakeRevenueCatApi([project(250)], page_size=100)
    ).test_connection(CREDENTIAL)
    assert "250 customers: a full nightly scan takes about 2 minutes" in small.message
    assert "Scheduled Data Exports bucket (transactions)" not in small.message
    api = FakeRevenueCatApi([project(1_200)], page_size=100)
    large = await RevenueCatConnector(transport=api).test_connection(CREDENTIAL)
    assert "at least 1,000 customers" in large.message
    assert f"re-read within {REREAD_DAYS} days or more" in large.message  # a lower bound from the probe
    assert "Scheduled Data Exports bucket (transactions) and the webhook" in large.message
    listed = [u for u in api.seen if u.split("?")[0].endswith(f"{PROJECT}/customers")]
    assert len(listed) == rc.SIZE_PROBE_PAGES  # the probe stops; it never reads the whole list


# --- selection --------------------------------------------------------------------------------------------


def _customers(ids: list[str], seen: Mapping[str, datetime]) -> list[dict[str, Any]]:
    return [{"customer_id": cid, "last_seen_at": seen[cid]} for cid in ids]


def test_the_selection_reads_new_and_moved_customers_and_everyone_within_the_bound() -> None:
    start = date(2026, 11, 1)
    ids = [f"c{i:04d}" for i in range(1_400)]
    seen = {cid: datetime(2026, 10, 1, tzinfo=UTC) for cid in ids}
    history = {cid: CustomerRead(seen[cid], datetime(2026, 10, 31, 3, tzinfo=UTC)) for cid in ids}
    last_read = {cid: date(2026, 10, 31) for cid in ids}
    limit = 400
    for night in range(45):
        today = start + timedelta(days=night)
        at = datetime.combine(today, datetime.min.time(), UTC) + timedelta(hours=3)
        new = [f"n{night:02d}{j}" for j in range(10)]  # ten new customers a night
        ids += new
        seen.update({cid: at - timedelta(hours=1) for cid in new})
        moved = ids[night * 7 : night * 7 + 20]  # twenty customers seen again
        seen.update({cid: at - timedelta(hours=2) for cid in moved})
        picked = select_customers(_customers(ids, seen), history, today, limit)
        assert picked == select_customers(_customers(ids, seen), history, today, limit)  # T-04
        assert len(picked) <= limit
        assert len(set(picked)) == len(picked)
        assert set(new) <= set(picked)
        assert set(moved) <= set(picked)
        for cid in picked:
            history[cid] = CustomerRead(seen[cid], at)
            last_read[cid] = today
        assert all((today - day).days < REREAD_DAYS for day in last_read.values())  # every customer re-read
        # the rolling share spreads the re-reads: no night reads (much) more than its share
        assert len(picked) <= len(new) + len(moved) + len(ids) // REREAD_DAYS * 2


def test_unchanged_customers_stay_within_the_bound_when_the_limit_has_no_slack() -> None:
    """P4 review r1: a hash slice per night is uneven, so a slice above the limit left customers behind and
    one below it left reads unused. With ``customers == days x limit`` (no slack at all) every unchanged
    customer still has to be re-read within the bound: spare reads must go to them before the deadline."""
    days, limit = REREAD_DAYS, 1_000
    ids = [f"c{i:07d}" for i in range(days * limit)]
    seen = datetime(2026, 10, 1, tzinfo=UTC)
    customers = [{"customer_id": cid, "last_seen_at": seen} for cid in ids]
    history = {cid: CustomerRead(seen, datetime(2026, 10, 31, 3, tzinfo=UTC)) for cid in ids}
    last_read = dict.fromkeys(ids, date(2026, 10, 31))
    for night in range(1, 3 * days):
        today = date(2026, 10, 31) + timedelta(days=night)
        picked = select_customers(customers, history, today, limit, days=days)
        assert len(picked) <= limit
        assert len(set(picked)) == len(picked)
        at = datetime.combine(today, datetime.min.time(), UTC) + timedelta(hours=3)
        for cid in picked:
            history[cid] = CustomerRead(seen, at)
            last_read[cid] = today
        late = [cid for cid, day in last_read.items() if (today - day).days >= days]
        assert not late, f"{len(late)} customers past the {days}-day bound on {today}"


def test_the_selection_order_under_a_tight_limit() -> None:
    today = date(2026, 11, 20)
    old_seen = datetime(2026, 10, 1, tzinfo=UTC)
    ids = ["overdue", "moved", "fresh", "never"]
    seen = {cid: old_seen for cid in ids} | {"moved": datetime(2026, 11, 19, tzinfo=UTC)}
    history = {
        "overdue": CustomerRead(old_seen, datetime(2026, 11, 20 - REREAD_DAYS, tzinfo=UTC)),
        "moved": CustomerRead(old_seen, datetime(2026, 11, 18, tzinfo=UTC)),
        "fresh": CustomerRead(old_seen, datetime(2026, 11, 19, tzinfo=UTC)),
    }
    customers = _customers(ids, seen)
    assert select_customers(customers, history, today, 1) == ["overdue"]
    assert select_customers(customers, history, today, 2) == ["overdue", "never"]
    assert select_customers(customers, history, today, 3) == ["overdue", "never", "moved"]
    # the rolling share spreads the one remaining customer over the nights before its deadline: one a night
    assert select_customers(customers, history, today, 10) == ["overdue", "never", "moved", "fresh"]
    assert budget.rolling_share([datetime(2026, 11, 19, tzinfo=UTC)], today, 10, REREAD_DAYS) == 1
    assert select_customers(customers, history, today, 0) == []


# --- bounded scan on the lake and the per-customer replacement rule (V-02) ---------------------------------

SNAPSHOT = ProjectSnapshot(
    projects=(Project("prj-b", "Budget", (), None, None, datetime(2026, 1, 1, tzinfo=UTC)),),
    connections=(Connection("conn-rc", "revenuecat", "project", "prj-b", "RevenueCat", "active", None),),
    bindings=(Binding("prj-b", "conn-rc", "revenuecat", "rc_project", PROJECT, "manual"),),
)


class Clock:
    def __init__(self, start: datetime) -> None:
        self.now = start

    def __call__(self) -> datetime:
        self.now += timedelta(minutes=1)
        return self.now


class Failing:
    """The fake API, refusing the reads of the given URL suffixes with a 404 (a refused request)."""

    def __init__(self, api: FakeRevenueCatApi) -> None:
        self.api = api
        self.refuse: tuple[str, ...] = ()

    async def __call__(self, request: Request) -> Response:
        if self.refuse and request.url.split("?")[0].endswith(self.refuse):
            body = {"object": "error", "type": "resource_missing", "message": "gone", "retryable": False}
            return Response(404, json.dumps(body).encode(), {"Content-Type": "application/json"})
        return await self.api(request)


def _sub(sid: str, status: str) -> dict[str, Any]:
    return {"object": "subscription", "id": sid, "product_id": "prodb", "status": status}


def _attr(name: str, value: str) -> dict[str, Any]:
    return {"object": "customer.attribute", "name": name, "value": value, "updated_at": 1_700_000_000_000}


def bounded(limit: int) -> Callable[[int, float], ScanPlan]:
    return lambda n, rps: ScanPlan(n, BUDGET_SECONDS + 1.0, bounded=True, read_limit=min(n, limit))


def build(tmp: Path) -> duckdb.DuckDBPyConnection:
    target = tmp / "mia.duckdb"
    target.unlink(missing_ok=True)
    rebuild_checked(tmp / "lake", target, load_models(models_dir()), load_catalog(catalog_dir()), SNAPSHOT)
    return duckdb.connect(str(target), read_only=True)


def core(conn: duckdb.DuckDBPyConnection, sql: str) -> list[tuple[Any, ...]]:
    return sorted(conn.execute(sql).fetchall())


async def test_a_bounded_scan_keeps_each_customers_newest_complete_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(rc, "plan_scan", bounded(2))
    p = project(3)
    a, b, c = (x["id"] for x in p.customers)
    p.subscriptions = {a: [_sub("sa", "active")], b: [_sub("sb", "active")], c: [_sub("sc", "active")]}
    p.attributes = {a: [_attr("$campaign", "spring")], b: [_attr("$campaign", "summer")]}
    api = Failing(FakeRevenueCatApi([p], page_size=100))
    clock = Clock(datetime(2026, 11, 1, 2, tzinfo=UTC))
    writer = LakeWriter(tmp_path / "lake", clock=clock)
    day = [date(2026, 11, 1)]

    def connector() -> RevenueCatConnector:
        return RevenueCatConnector(
            CREDENTIAL, transport=api, now=lambda: datetime.combine(day[0], datetime.min.time(), UTC)
        )

    def client() -> HttpClient:
        return make_client(connector().egress_domains, api)

    # night 1: the budget reads two of the three never-read customers (list order)
    night1 = connector()
    records = await night1.pull_to_lake(client(), writer, PROJECT)
    assert night1.last_plan is not None
    assert night1.last_plan.bounded
    assert [r.stream for r in records] == list(rc.STREAMS)
    history = read_history(tmp_path / "lake", rc.SOURCE, PROJECT)
    assert set(history) == {a, b}
    conn = build(tmp_path)
    assert core(conn, "SELECT user_key, subscription_id, status FROM core.subscriptions") == [
        (a, "sa", "active"),
        (b, "sb", "active"),
    ]
    assert core(conn, "SELECT user_key FROM core.customers") == [(a,), (b,), (c,)]  # the list is complete
    conn.close()

    # night 2: c was never read; a and b were seen again; a's attribute is gone
    day[0] = date(2026, 11, 2)
    p.customers[0]["last_seen_at"] = _ms(datetime(2026, 11, 1, 20, tzinfo=UTC))
    p.customers[1]["last_seen_at"] = _ms(datetime(2026, 11, 1, 21, tzinfo=UTC))
    p.subscriptions[a] = [_sub("sa", "expired")]
    p.attributes.pop(a)
    p.subscriptions[b] = [_sub("sb", "expired")]
    api.refuse = (f"/customers/{b}/purchases",)
    night2 = connector()
    result = await night2.scan_project(
        client(), PROJECT, history=lambda: read_history(tmp_path / "lake", rc.SOURCE, PROJECT)
    )
    # limit 2: a and b had a subscription at their last read, so they come first (P14.10), ahead of the
    # never-read c; b's refused read publishes nothing
    assert result.read == {a}
    api.refuse = (f"/customers/{a}/purchases",)  # now refuse a: its read publishes nothing
    monkeypatch.setattr(rc, "plan_scan", bounded(3))
    night2 = connector()
    await night2.pull_to_lake(client(), writer, PROJECT)
    history = read_history(tmp_path / "lake", rc.SOURCE, PROJECT)
    assert history[c].read_at == history[b].read_at  # b and c read in full tonight
    assert history[a].read_at < history[b].read_at  # a's failed read keeps night 1 as its last read
    assert history[a].last_seen_at == datetime(2026, 11, 1, tzinfo=UTC)  # so a still counts as moved
    conn = build(tmp_path)
    assert core(conn, "SELECT user_key, subscription_id, status FROM core.subscriptions") == [
        (a, "sa", "active"),  # the failed read published nothing: night 1 stays
        (b, "sb", "expired"),  # read in full tonight
        (c, "sc", "active"),
    ]
    conn.close()

    # night 3: a is read in full; its attribute is gone, so its marker row replaces the old attribute
    day[0] = date(2026, 11, 3)
    api.refuse = ()
    await connector().pull_to_lake(client(), writer, PROJECT)
    conn = build(tmp_path)
    assert core(conn, "SELECT user_key, status FROM core.subscriptions") == [
        (a, "expired"),
        (b, "expired"),
        (c, "active"),
    ]
    assert core(conn, "SELECT user_key, value FROM core.customer_attributes") == [(b, "summer")]
    raw_markers = conn.execute(
        "SELECT count(*) FROM raw.revenuecat__customer_attributes WHERE name IS NULL"
    ).fetchone()
    assert raw_markers is not None
    assert raw_markers[0] > 0
    conn.close()


async def test_the_models_follow_the_declared_per_customer_rule(tmp_path: Path) -> None:
    """core.subscriptions equals ``resolve('replace_scope', ...)`` with the scope account x customer."""
    stream = RevenueCatConnector().spec.stream("subscriptions")
    assert stream.replacement.scope == ("account", "customer_id")
    p = project(3)
    a, b, c = (x["id"] for x in p.customers)
    p.subscriptions = {a: [_sub("s1", "active"), _sub("s2", "active")], b: [_sub("s3", "active")]}
    api = FakeRevenueCatApi([p], page_size=100)
    writer = LakeWriter(tmp_path / "lake", clock=Clock(datetime(2026, 11, 1, tzinfo=UTC)))
    snapshots = []
    for change in range(3):
        if change == 1:
            p.subscriptions[a] = [_sub("s1", "expired")]  # s2 disappears
            p.subscriptions[c] = [_sub("s4", "active")]
        if change == 2:
            p.subscriptions.pop(b)  # b now has none: its marker row replaces s3
        snapshots.append(copy.deepcopy(p.subscriptions))
        await RevenueCatConnector(CREDENTIAL, transport=api).pull_to_lake(
            make_client(RevenueCatConnector().egress_domains, api), writer, PROJECT
        )
    conn = build(tmp_path)
    pulls = conn.execute(
        "SELECT r.pull_id, l.pulled_at, r.customer_id, r.subscription_id, r.status "
        "FROM raw.revenuecat__subscriptions AS r JOIN raw.published_pulls AS l ON l.data_pull_id = r.pull_id "
        "AND l.stream = 'subscriptions'"
    ).fetchall()
    core_rows = core(conn, "SELECT user_key, subscription_id, status FROM core.subscriptions")
    conn.close()

    class P:
        def __init__(self, pid: str, scope: str, at: datetime, rows: list[tuple[Any, Any]]) -> None:
            self.pull_id, self.scope, self.pulled_at, self.rows = pid, scope, at, rows
            self.source_revision, self.complete = None, True

    grouped: dict[tuple[str, str], list[tuple[Any, Any]]] = {}
    at_of: dict[str, datetime] = {}
    for pid, at, cid, sid, status in pulls:
        grouped.setdefault((pid, cid), []).append((sid, status))
        at_of[pid] = at
    resolved = resolve(
        "replace_scope", [P(f"{pid}/{cid}", cid, at_of[pid], r) for (pid, cid), r in grouped.items()], None
    )
    expected = sorted((cid, sid, status) for cid, sid, status in resolved.core if sid is not None)
    assert core_rows == expected == [(a, "s1", "expired"), (c, "s4", "active")]
    assert snapshots[-1] == {a: [_sub("s1", "expired")], c: [_sub("s4", "active")]}


def test_a_lake_without_the_details_column_counts_every_customer_as_read(tmp_path: Path) -> None:
    """A full scan written before P4.21 has no ``details_read``: it read every customer."""
    old = pa.schema([f for f in rc.SCHEMAS["customers"] if f.name != "details_read"])
    writer = LakeWriter(tmp_path / "lake", clock=Clock(datetime(2026, 10, 1, tzinfo=UTC)))
    seen = datetime(2026, 9, 30, tzinfo=UTC)
    rows: list[dict[str, Any]] = [
        {"customer_id": "old1", "last_seen_at": seen},
        {"customer_id": "old2", "last_seen_at": None},
    ]
    batch = pa.RecordBatch.from_pylist([{f.name: r.get(f.name) for f in old} for r in rows], schema=old)
    record = writer.write_pull(PullMeta(rc.SOURCE, "customers", PROJECT), old, [batch])
    history = read_history(tmp_path / "lake", rc.SOURCE, PROJECT)
    assert history == {
        "old1": CustomerRead(seen, record.pulled_at),
        "old2": CustomerRead(None, record.pulled_at),
    }
    assert read_history(tmp_path / "lake", rc.SOURCE, "other") == {}


def test_read_history_is_the_same_after_a_schema_promoting_compaction(tmp_path: Path) -> None:
    """P4.26: a closed month holding a legacy scan (no ``details_read``) and a P4.21 scan is merged into one
    file whose legacy rows carry a NULL flag; those customers stay read, the false ones stay unread."""
    lake = tmp_path / "lake"
    clock = Clock(datetime(2026, 10, 1, tzinfo=UTC))
    writer = LakeWriter(lake, clock=clock)
    seen = datetime(2026, 9, 30, tzinfo=UTC)
    _write(
        writer,
        "customers",
        [{"customer_id": c, "last_seen_at": seen} for c in ("old1", "old2", "old3")],
        LEGACY_CUSTOMERS,
    )
    clock.now = datetime(2026, 10, 2, tzinfo=UTC)  # the next night: a bounded P4.21 scan read new1 only
    _write(
        writer,
        "customers",
        [{"customer_id": "new1", "details_read": True}, {"customer_id": "new2", "details_read": False}],
    )
    before = read_history(lake, rc.SOURCE, PROJECT)
    assert set(before) == {"old1", "old2", "old3", "new1"}

    report = Compactor(lake, clock=Clock(datetime(2026, 12, 15, tzinfo=UTC))).compact()
    merged = [r for r in report.compacted if r.stream == "customers"]
    assert len(merged) == 1  # one file for October, with the promoted schema
    flags = pq.read_table(lake / merged[0].file.path, columns=["customer_id", "details_read"]).to_pylist()
    assert {r["customer_id"]: r["details_read"] for r in flags}["old1"] is None
    assert read_history(lake, rc.SOURCE, PROJECT) == before


# --- review r1: legacy full scans and transferred subscriptions -------------------------------------------


def _write(
    writer: LakeWriter, stream: str, rows: list[dict[str, Any]], schema: pa.Schema | None = None
) -> None:
    schema = schema or rc.SCHEMAS[stream]
    batches = [pa.RecordBatch.from_pylist(rows, schema=schema)] if rows else []
    writer.write_pull(PullMeta(rc.SOURCE, stream, PROJECT), schema, batches)


LEGACY_CUSTOMERS = pa.schema([f for f in rc.SCHEMAS["customers"] if f.name != "details_read"])


def legacy_scan(writer: LakeWriter, customers: list[str], items: Mapping[str, list[dict[str, Any]]]) -> None:
    """A full scan as written before P4.21: the list first, no ``details_read``, no marker rows."""
    _write(writer, "customers", [{"customer_id": c} for c in customers], LEGACY_CUSTOMERS)
    for stream in rc.PER_CUSTOMER_STREAMS:
        _write(writer, stream, items.get(stream, []))


def new_scan(
    writer: LakeWriter, customers: list[str], read: set[str], items: Mapping[str, list[dict[str, Any]]]
) -> None:
    """A P4.21 scan: the per-customer streams with marker rows first, then the list with ``details_read``."""
    for stream in rc.PER_CUSTOMER_STREAMS:
        _write(writer, stream, rc.with_read_markers(stream, items.get(stream, []), read))
    _write(writer, "customers", [{"customer_id": c, "details_read": c in read} for c in customers])


def _s(cid: str, sid: str, status: str = "active") -> dict[str, Any]:
    return {"customer_id": cid, "subscription_id": sid, "status": status}


def _p(cid: str, pid: str) -> dict[str, Any]:
    return {"customer_id": cid, "purchase_id": pid, "store_purchase_identifier": f"store-{pid}"}


def _a(cid: str, name: str) -> dict[str, Any]:
    return {"customer_id": cid, "name": name, "value": "v"}


def per_customer_core(conn: duckdb.DuckDBPyConnection) -> dict[str, list[tuple[Any, ...]]]:
    return {
        "subscriptions": core(conn, "SELECT user_key, subscription_id, status FROM core.subscriptions"),
        "transactions": core(
            conn,
            "SELECT rc_last_seen_app_user_id_alias, transaction_id FROM core.transactions"
            " WHERE observation_source = 'rest'",
        ),
        "attributes": core(conn, "SELECT user_key, key FROM core.customer_attributes"),
        "xref": core(
            conn, "SELECT copy_id FROM link.transaction_xref WHERE copy_source = 'revenuecat_rest_purchase'"
        ),
    }


def test_a_legacy_full_scan_without_a_customers_items_still_removes_them(tmp_path: Path) -> None:
    """A pre-P4.21 scan wrote no marker rows: a listed customer without rows in it has none (P4 review r1)."""
    clock = Clock(datetime(2026, 10, 1, tzinfo=UTC))
    writer = LakeWriter(tmp_path / "lake", clock=clock)
    legacy_scan(
        writer,
        ["c1", "c2"],
        {
            "subscriptions": [_s("c1", "s1"), _s("c2", "s2")],
            "purchases": [_p("c1", "p1")],
            "customer_attributes": [_a("c1", "$campaign")],
        },
    )
    clock.now = datetime(2026, 10, 2, tzinfo=UTC)  # the next night
    legacy_scan(writer, ["c1", "c2"], {"subscriptions": [_s("c2", "s2")]})
    conn = build(tmp_path)
    assert per_customer_core(conn) == {
        "subscriptions": [("c2", "s2", "active")],
        "transactions": [],
        "attributes": [],
        "xref": [],
    }
    conn.close()

    # the first bounded scan after the upgrade reads c2 only: c1 keeps the legacy state (nothing)
    clock.now = datetime(2026, 10, 3, tzinfo=UTC)  # the next night
    new_scan(writer, ["c1", "c2"], {"c2"}, {"subscriptions": [_s("c2", "s2", "expired")]})
    conn = build(tmp_path)
    assert per_customer_core(conn)["subscriptions"] == [("c2", "s2", "expired")]
    conn.close()


def test_the_first_bounded_scan_after_a_legacy_scan_keeps_the_unread_customers(tmp_path: Path) -> None:
    clock = Clock(datetime(2026, 10, 1, tzinfo=UTC))
    writer = LakeWriter(tmp_path / "lake", clock=clock)
    legacy_scan(
        writer,
        ["c1", "c2"],
        {
            "subscriptions": [_s("c1", "s1"), _s("c2", "s2")],
            "purchases": [_p("c1", "p1"), _p("c2", "p2")],
            "customer_attributes": [_a("c1", "$campaign")],
        },
    )
    clock.now = datetime(2026, 10, 2, tzinfo=UTC)  # the next night
    new_scan(writer, ["c1", "c2"], {"c2"}, {"subscriptions": [_s("c2", "s2", "expired")]})
    conn = build(tmp_path)
    assert per_customer_core(conn) == {
        "subscriptions": [("c1", "s1", "active"), ("c2", "s2", "expired")],
        "transactions": [("c1", "p1")],  # c2's read has no purchase: its marker replaced p2
        "attributes": [("c1", "$campaign")],
        "xref": [("p1",)],
    }
    conn.close()


def test_a_transferred_subscription_has_one_owner_before_its_old_customer_is_read_again(
    tmp_path: Path,
) -> None:
    """The newest observation of a subscription or purchase wins across customers (P4 review r1)."""
    clock = Clock(datetime(2026, 11, 1, tzinfo=UTC))
    writer = LakeWriter(tmp_path / "lake", clock=clock)
    new_scan(
        writer,
        ["a", "b"],
        {"a", "b"},
        {"subscriptions": [_s("a", "s")], "purchases": [_p("a", "p")]},
    )
    clock.now = datetime(2026, 11, 2, tzinfo=UTC)  # the next night
    # s and p moved to b; the bounded scan reads b only, a keeps its night-1 read
    new_scan(writer, ["a", "b"], {"b"}, {"subscriptions": [_s("b", "s")], "purchases": [_p("b", "p")]})
    conn = build(tmp_path)
    assert per_customer_core(conn) == {
        "subscriptions": [("b", "s", "active")],
        "transactions": [("b", "p")],
        "attributes": [],
        "xref": [("p",)],
    }
    conn.close()

    # b is deleted in RevenueCat before a is read again: a's older observation does not come back
    clock.now = datetime(2026, 11, 3, tzinfo=UTC)  # the next night
    new_scan(writer, ["a"], set(), {})
    conn = build(tmp_path)
    assert per_customer_core(conn)["subscriptions"] == []
    assert per_customer_core(conn)["transactions"] == []
    conn.close()


# --- P14.10: known subscribers first ----------------------------------------------------------------------


def test_known_subscribers_are_read_every_bounded_night() -> None:
    """P14.10: a store renewal, expiry or billing retry does not move ``last_seen_at``, so a subscriber who
    does not open the app was re-read only when the rolling slice reached them (up to 14 days stale). A
    customer whose last complete read had a subscription or purchase is read every bounded night."""
    today = date(2026, 12, 7)
    seen = datetime(2026, 10, 1, tzinfo=UTC)
    customers: list[dict[str, Any]] = []
    history: dict[str, CustomerRead] = {}
    for i in range(119_000):  # anonymous customers, read 0..13 days ago, unchanged since
        cid = f"a{i:06d}"
        customers.append({"customer_id": cid, "last_seen_at": seen})
        at = datetime.combine(today - timedelta(days=i % REREAD_DAYS), datetime.min.time(), UTC)
        history[cid] = CustomerRead(seen, at + timedelta(hours=3))
    subscribers = [f"s{i:04d}" for i in range(1_000)]
    five_days_ago = datetime.combine(today - timedelta(days=5), datetime.min.time(), UTC) + timedelta(hours=3)
    for cid in subscribers:
        customers.append({"customer_id": cid, "last_seen_at": seen})
        history[cid] = CustomerRead(seen, five_days_ago, has_items=True)
    picked = select_customers(customers, history, today, 20_000)
    assert len(picked) <= 20_000
    assert set(subscribers) <= set(picked)
    assert picked[: len(subscribers)] == subscribers  # tier 0: ahead of every other tier


def test_known_subscribers_are_capped_at_the_limit_and_the_card_warns() -> None:
    today = date(2026, 12, 7)
    seen = datetime(2026, 10, 1, tzinfo=UTC)
    at = datetime(2026, 12, 6, 3, tzinfo=UTC)
    ids = [f"s{i}" for i in range(5)]
    history = {cid: CustomerRead(seen, at, has_items=True) for cid in ids}
    customers = _customers([*ids, "never"], dict.fromkeys([*ids, "never"], seen))
    assert select_customers(customers, history, today, 3) == ["s0", "s1", "s2"]
    plan = ScanPlan(200_000, BUDGET_SECONDS * 3, bounded=True, read_limit=3, subscribers=5)
    assert "5 customers with a subscription or purchase exceed the 3 customers" in plan.card_text(RPS)
    quiet = ScanPlan(200_000, BUDGET_SECONDS * 3, bounded=True, read_limit=10, subscribers=5)
    assert "exceed" not in quiet.card_text(RPS)
    assert "every known subscriber" in quiet.card_text(RPS)


def test_read_history_marks_customers_whose_last_complete_read_had_items(tmp_path: Path) -> None:
    """``has_items`` comes from the per-customer streams' non-marker rows of the customer's newest read."""
    clock = Clock(datetime(2026, 12, 1, tzinfo=UTC))
    lake = tmp_path / "lake"
    writer = LakeWriter(lake, clock=clock)
    new_scan(
        writer,
        ["sub", "buyer", "anon", "lapsed"],
        {"sub", "buyer", "anon", "lapsed"},
        {
            "subscriptions": [_s("sub", "s1", "expired"), _s("lapsed", "s2")],
            "purchases": [_p("buyer", "p1")],
            "customer_attributes": [_a("anon", "$campaign")],  # attributes alone are no item
        },
    )
    clock.now = datetime(2026, 12, 2, tzinfo=UTC)  # the next night reads lapsed only: its items are gone
    new_scan(writer, ["sub", "buyer", "anon", "lapsed"], {"lapsed"}, {})
    history = read_history(lake, rc.SOURCE, PROJECT)
    assert {cid: read.has_items for cid, read in history.items()} == {
        "sub": True,
        "buyer": True,
        "anon": False,
        "lapsed": False,
    }


async def test_a_bounded_scan_reads_the_known_subscribers_from_the_lake(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """End to end: night 1 reads everyone, night 2 (limit 1, nobody moved) reads the subscriber."""
    p = project(3)
    a, b, c = (str(x["id"]) for x in p.customers)
    p.subscriptions = {c: [_sub("sc", "active")]}
    api = FakeRevenueCatApi([p], page_size=100)
    clock = Clock(datetime(2026, 12, 1, tzinfo=UTC))
    writer = LakeWriter(tmp_path / "lake", clock=clock)
    day = [date(2026, 12, 1)]

    async def night() -> set[str]:
        clock.now = datetime.combine(day[0], datetime.min.time(), UTC)
        connector = RevenueCatConnector(CREDENTIAL, transport=api, now=lambda: clock.now)
        await connector.pull_to_lake(make_client(connector.egress_domains, api), writer, PROJECT)
        history = read_history(tmp_path / "lake", rc.SOURCE, PROJECT)
        return {cid for cid, read in history.items() if read.read_at.date() == day[0]}

    assert await night() == {a, b, c}
    monkeypatch.setattr(rc, "plan_scan", bounded(1))
    day[0] = date(2026, 12, 2)
    assert await night() == {c}
