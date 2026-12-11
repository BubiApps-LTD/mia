# SPDX-License-Identifier: AGPL-3.0-only

"""P15.11: the RevenueCat REST scan's coverage is one answer in ``sync_status`` and provenance.

- **sync_status:** the ``customers`` row of a RevenueCat connection carries ``scan_coverage``, counted by MIA
  over that connection's own lake accounts (U-09): listed, read in the newest scan, read at least once (in
  total and per per-customer stream), never read, known subscribers not read in the newest scan, and the
  oldest last read.
- **Provenance:** a query of ``core.transactions`` carries one generated caveat ``<table>#scan_coverage``
  quoting the same figures for the ``subscription_transactions`` stream.
- **Per stream:** a read from before P14.11 wrote no ``subscription_transactions`` rows, so it counts as read
  for the list but never read for revenue.
- **Catalog:** the coverage pitfalls point at ``scan_coverage`` instead of a SQL rule over ``details_read``.
"""

import json
import shutil
from collections.abc import Callable, Iterator
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any, cast

import pyarrow as pa
import pytest
from sqlalchemy import Engine

from mia.connectors.base import make_client
from mia.connectors.revenuecat import RevenueCatConnector
from mia.connectors.revenuecat import connector as rc
from mia.connectors.revenuecat.budget import BUDGET_SECONDS, ScanPlan
from mia.connectors.revenuecat.fake import FakeProject, FakeRevenueCatApi
from mia.lake.writer import LakeWriter, PullMeta
from mia.mcp import scan_coverage
from mia.mcp.reader import Caller, ReadService
from mia.mcp.sandbox.runner import Worker
from mia.state import open_state, state_path
from mia.state.connections import record_lake_account
from mia.state.generations import PUBLISHED_DIR, GenerationStore, generation_file
from mia.state.projects import ProjectStore
from mia.warehouse.catalog import catalog_dir, load_catalog
from mia.warehouse.graph import load_models, models_dir
from tests._versions_oracle import rebuild_checked
from tests.unit.test_raw_catalog import _FileWorker

PROJECT = "pilot"
CONNECTION = "revenuecat-pilot"
RC_PROJECT = "proj1a2b3c4d"
OTHER = "other"
OTHER_CONNECTION = "revenuecat-other"
OTHER_RC_PROJECT = "proj9z8y7x6w"
CREDENTIAL = {"secret_key": "sk_coverage_not_a_real_key"}
CALLER = Caller("tok", ("read",), (PROJECT,))
FIRST_NIGHT = datetime(2026, 12, 1, 2, tzinfo=UTC)


class _Clock:
    def __init__(self, now: datetime) -> None:
        self.now = now

    def __call__(self) -> datetime:
        return self.now


def bounded(limit: int) -> Callable[..., ScanPlan]:
    return lambda n, rps, **_: ScanPlan(n, BUDGET_SECONDS + 1.0, bounded=True, read_limit=min(n, limit))


def _sub(sid: str) -> dict[str, Any]:
    return {
        "object": "subscription",
        "id": sid,
        "product_id": "prod1",
        "status": "active",
        "store": "app_store",
    }


def fake_project(pid: str, ids: list[str], subscribers: list[str]) -> FakeProject:
    p = FakeProject(pid, pid)
    p.apps = [{"object": "app", "id": f"app{pid}", "name": "A", "type": "app_store", "project_id": pid}]
    p.products = [{"object": "product", "id": "prod1", "store_identifier": "p1", "type": "subscription"}]
    seen = int(datetime(2026, 11, 30, tzinfo=UTC).timestamp() * 1000)
    p.customers = [{"object": "customer", "id": cid, "last_seen_at": seen} for cid in ids]
    p.subscriptions = {cid: [_sub(f"sub{cid}")] for cid in subscribers}
    return p


@pytest.fixture
def engine(data_dir: Path) -> Iterator[Engine]:
    opened = open_state(state_path(data_dir))
    store = ProjectStore(opened)
    for project, connection, account in (
        (PROJECT, CONNECTION, RC_PROJECT),
        (OTHER, OTHER_CONNECTION, OTHER_RC_PROJECT),
    ):
        store.create_project(project.title(), project_id=project)
        store.add_connection(
            connection,
            source="revenuecat",
            level="project",
            display_name="RevenueCat",
            owner_project_id=project,
        )
        store.set_connection_status(connection, "active")
        store.bind(project, connection, "rc_project", account)
        assert record_lake_account(opened, connection, "revenuecat", account)
    yield opened
    opened.dispose()


async def _scan(api: FakeRevenueCatApi, writer: LakeWriter, account: str, day: date) -> list[Any]:
    connector = RevenueCatConnector(
        CREDENTIAL, transport=api, now=lambda: datetime.combine(day, datetime.min.time(), UTC)
    )
    return await connector.pull_to_lake(make_client(connector.egress_domains, api), writer, account)


def _publish(data_dir: Path, engine: Engine) -> ReadService:
    target = data_dir / "mia.duckdb"
    target.unlink(missing_ok=True)
    snapshot = ProjectStore(engine).snapshot()
    rebuild_checked(
        data_dir / "lake", target, load_models(models_dir()), load_catalog(catalog_dir()), snapshot
    )
    store = GenerationStore(engine)
    current = store.current()
    n = 1 if current is None else current.n + 1
    published = data_dir / PUBLISHED_DIR / generation_file(n)
    published.parent.mkdir(exist_ok=True)
    shutil.copyfile(target, published)
    store.record_and_switch(n, published.stat().st_size)
    worker = _FileWorker(published)
    return ReadService(lambda: engine, lambda: cast("Worker", worker))


def _customers_row(reader: ReadService) -> dict[str, Any]:
    rows = [
        s
        for s in reader.sync_status(CALLER, PROJECT)["streams"]
        if s["connection_id"] == CONNECTION and s["stream"] == "customers"
    ]
    assert len(rows) == 1, rows
    return cast("dict[str, Any]", rows[0])


def _coverage_caveat(reader: ReadService, sql: str) -> dict[str, Any]:
    page = reader.sql_query(CALLER, PROJECT, sql)
    caveats = page.structured["provenance"]["caveats"]  # type: ignore[index]
    found = [c for c in caveats if str(c.get("id", "")).endswith("#scan_coverage")]
    assert len(found) == 1, caveats
    return cast("dict[str, Any]", found[0])


async def test_sync_status_reports_revenuecat_scan_coverage(
    data_dir: Path, engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    ids = [f"c{i:02d}" for i in range(10)]
    pilot = fake_project(RC_PROJECT, ids, subscribers=ids[:2])
    other = fake_project(OTHER_RC_PROJECT, [f"o{i}" for i in range(3)], subscribers=[])
    api = FakeRevenueCatApi([pilot, other], page_size=100)
    clock = _Clock(FIRST_NIGHT)
    writer = LakeWriter(data_dir / "lake", clock=clock)

    monkeypatch.setattr(rc, "plan_scan", bounded(4))
    nights: list[datetime] = []
    for _night in range(3):
        records = await _scan(api, writer, RC_PROJECT, clock.now.date())
        nights.append(records[0].pulled_at)  # the customers pull (STREAMS order)
        clock.now += timedelta(days=1)
    monkeypatch.setattr(rc, "plan_scan", bounded(100))
    await _scan(api, writer, OTHER_RC_PROJECT, clock.now.date())
    reader = _publish(data_dir, engine)

    # night 1 reads c00..c03 (never read, list order); nights 2 and 3 the two subscribers first, then two
    # never-read customers each: c04, c05, then c06, c07. c08 and c09 were never read.
    coverage = _customers_row(reader)["scan_coverage"]
    assert coverage["customers_listed"] == 10
    assert coverage["read_newest_scan"] == 4
    assert coverage["read_at_least_once"] == 8
    assert coverage["never_read"] == 2
    assert coverage["known_subscribers"] == 2
    assert coverage["subscribers_not_read_newest_scan"] == 0
    assert coverage["oldest_last_read_at"] == nights[0].strftime("%Y-%m-%dT%H:%M:%SZ")  # c02, c03
    assert coverage["newest_scan_at"] == nights[2].strftime("%Y-%m-%dT%H:%M:%SZ")
    assert coverage["read_at_least_once_by_stream"]["subscription_transactions"] == 8
    assert coverage["never_read_by_stream"]["subscription_transactions"] == 2
    assert "history complete" in coverage["meaning"]
    assert "state fresh" in coverage["meaning"]

    # U-09: the other project's RevenueCat connection never shows, and its 3 customers never count
    status = reader.sync_status(CALLER, PROJECT)
    assert OTHER_CONNECTION not in {s["connection_id"] for s in status["streams"]}
    assert OTHER_RC_PROJECT not in json.dumps(status)

    caveat = _coverage_caveat(reader, "SELECT count(*) AS n FROM core.transactions")
    assert caveat["id"] == "core.transactions#scan_coverage"
    assert caveat["untrusted"] is False  # MIA's own count, not source text (S-08)
    assert "8 of 10 listed customers" in caveat["text"]
    assert "2 never read" in caveat["text"]
    assert len(caveat["text"]) <= 300  # one footer line (ADR-0042)

    # the portfolio sees each connection's own coverage
    everyone = Caller("tok_all", ("read",), None)
    rows = {
        s["connection_id"]: s.get("scan_coverage")
        for s in reader.sync_status(everyone, "portfolio")["streams"]
        if s["stream"] == "customers"
    }
    assert rows[CONNECTION]["customers_listed"] == 10
    assert rows[OTHER_CONNECTION]["customers_listed"] == 3
    assert rows[OTHER_CONNECTION]["never_read"] == 0


async def test_scan_coverage_counts_only_reads_that_include_the_revenue_streams(
    data_dir: Path, engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    ids = ["c1", "c2", "c3", "c4"]
    clock = _Clock(FIRST_NIGHT)
    writer = LakeWriter(data_dir / "lake", clock=clock)
    # a legacy full scan (before P4.21 and P14.11): no details_read column, no transactions or events pull
    legacy = pa.schema([f for f in rc.SCHEMAS["customers"] if f.name != "details_read"])
    customers = [{"customer_id": cid} for cid in ids]
    writer.write_pull(
        PullMeta(source="revenuecat", stream="customers", account_id=RC_PROJECT, api_version=rc.API_VERSION),
        legacy,
        [pa.RecordBatch.from_pylist(customers, schema=legacy)],
    )
    subs = [{"subscription_id": f"sub{cid}", "customer_id": cid, "store": "app_store"} for cid in ids]
    writer.write_pull(
        PullMeta(
            source="revenuecat", stream="subscriptions", account_id=RC_PROJECT, api_version=rc.API_VERSION
        ),
        rc.SCHEMAS["subscriptions"],
        [pa.RecordBatch.from_pylist(subs, schema=rc.SCHEMAS["subscriptions"])],
    )
    clock.now += timedelta(days=1)
    # one scan after P14.11 reads the two oldest subscribers: c1 and c2 (both get transactions markers)
    project = fake_project(RC_PROJECT, ids, subscribers=ids)
    api = FakeRevenueCatApi([project], page_size=100)
    monkeypatch.setattr(rc, "plan_scan", bounded(2))
    await _scan(api, writer, RC_PROJECT, clock.now.date())
    reader = _publish(data_dir, engine)

    coverage = _customers_row(reader)["scan_coverage"]
    assert coverage["read_at_least_once"] == 4  # every customer has a complete read of the list
    assert coverage["read_newest_scan"] == 2
    assert coverage["read_at_least_once_by_stream"]["subscription_transactions"] == 2
    assert coverage["never_read_by_stream"]["subscription_transactions"] == 2
    assert coverage["read_at_least_once_by_stream"]["subscriptions"] == 4
    caveat = _coverage_caveat(reader, "SELECT count(*) AS n FROM core.transactions")
    assert "2 of 4 listed customers read at least once with subscription transactions" in caveat["text"]
    assert "2 never read" in caveat["text"]
    events = _coverage_caveat(reader, "SELECT count(*) AS n FROM core.revenue_events")
    assert "with customer events" in events["text"]


@pytest.mark.parametrize(
    ("table", "name"),
    [
        ("core.transactions", None),
        ("core.revenue_events", None),
        ("raw.revenuecat__customers", "details_read"),
    ],
)
def test_coverage_pitfalls_point_at_scan_coverage(table: str, name: str | None) -> None:
    catalog = load_catalog(catalog_dir()).datasets
    texts = list(catalog[table].pitfalls)
    assert not any("newest customers pull" in t for t in texts), table
    assert any("scan_coverage" in t for t in texts), table


def test_scan_streams_match_the_connector() -> None:
    from mia.connectors.revenuecat import budget

    assert scan_coverage.PER_CUSTOMER_STREAMS == rc.PER_CUSTOMER_STREAMS
    assert scan_coverage.ITEM_STREAMS == budget.ITEM_STREAMS
    assert scan_coverage.SOURCE == rc.SOURCE
