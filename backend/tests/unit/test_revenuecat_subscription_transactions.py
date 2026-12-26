# SPDX-License-Identifier: AGPL-3.0-only

"""P14.11: RevenueCat subscription transactions and customer events through REST.

A subscription-only project without a Scheduled Data Export had no transaction-level revenue: the nightly REST
read asked only for each customer's subscriptions, purchases (non-subscription) and attributes, so
``core.transactions`` and ``core.revenue_events`` stayed empty. The read now also asks, per customer, for its
event history (``/customers/{id}/events``) and, per App Store or Play Store subscription, for every
transaction (``/subscriptions/{id}/transactions?sort=purchased_at``); a web-store subscription is not asked.

- A fixture scan of one Play subscription with three renewals in ARS and one App Store subscription with two
  in USD builds ``core.transactions`` with five ``rest`` rows: the store transaction ids, price = local gross
  with its currency, price_usd = RevenueCat's USD gross, the parent subscription's store and country, and
  source_date = the UTC day of purchased_at. ``link.transaction_xref`` holds the five copies.
- A second scan in which one renewal disappeared removes it (replace_scope by account x customer); the
  versions replay both scans (the as-of oracle of ``rebuild_checked``).
- ``core.revenue_events`` has one ``rest`` row per event id; an event the webhook also delivered keeps only
  the webhook copy.
- The budget counts four requests per customer plus one per App Store or Play Store subscription, and the
  read history counts each customer's store subscriptions for the next night's plan.
"""

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import duckdb
import pyarrow as pa
import pytest

from mia.connectors.base import ConnectionFacts, make_client
from mia.connectors.revenuecat import RevenueCatConnector, budget
from mia.connectors.revenuecat.fake import FakeProject, FakeRevenueCatApi, customer_event, renewal
from mia.connectors.revenuecat.webhook import WEBHOOK_SCHEMA
from mia.lake.writer import LakeWriter, PullMeta
from mia.state.projects import Binding, Connection, Project, ProjectSnapshot
from mia.warehouse.catalog import catalog_dir, load_catalog
from mia.warehouse.graph import load_models, models_dir
from tests._versions_oracle import rebuild_checked

PROJECT = "projsubtx"
CREDENTIAL = {"secret_key": "sk_subtx_not_a_real_key"}
CREATED = datetime(2026, 1, 1, tzinfo=UTC)
SNAPSHOT = ProjectSnapshot(
    projects=(
        Project("prj-vpn", "VPN", (), None, None, CREATED),
        Project("prj-other", "Other", (), None, None, CREATED),
    ),
    connections=(Connection("conn-rc", "revenuecat", "project", "prj-vpn", "RevenueCat", "active", None),),
    bindings=(Binding("prj-vpn", "conn-rc", "revenuecat", "rc_project", PROJECT, "manual"),),
)


def _ms(day: str, hour: int = 0) -> int:
    return int(datetime.fromisoformat(f"{day}T{hour:02d}:00:00+00:00").timestamp() * 1000)


def _money(currency: str, gross: str, commission: str, tax: str, proceeds: str) -> dict[str, Any]:
    return {"currency": currency, "gross": gross, "commission": commission, "tax": tax, "proceeds": proceeds}


def _sub(sid: str, cid: str, store: str, country: str, product: str) -> dict[str, Any]:
    return {"object": "subscription", "id": sid, "customer_id": cid, "product_id": product, "store": store,
            "environment": "production", "country": country, "status": "active",
            "starts_at": _ms("2026-01-01")}  # fmt: skip


def world() -> FakeProject:
    p = FakeProject(PROJECT, "VPN")
    p.apps = [{"object": "app", "id": "appa", "name": "VPN Android", "type": "play_store"}]
    p.products = [
        {"object": "product", "id": "prodp", "store_identifier": "vpn_month", "type": "subscription"}
    ]
    p.customers = [
        {"object": "customer", "id": cid, "last_seen_at": _ms("2026-01-20")}
        for cid in ("ar-user", "us-user", "web-user")
    ]
    p.subscriptions = {
        "ar-user": [_sub("subplay", "ar-user", "play_store", "AR", "prodp")],
        "us-user": [_sub("subapp", "us-user", "app_store", "US", "prodi")],
        "web-user": [_sub("substripe", "web-user", "stripe", "DE", "prodw")],
    }
    ars = [("GPA.1111-0001", "2025-11-14", "4999.00", "750.00", "867.60", "3381.40"),
           ("GPA.1111-0001..0", "2025-12-14", "4999.00", "750.00", "867.60", "3381.40"),
           ("GPA.1111-0001..1", "2026-01-13", "5999.00", "900.00", "1041.15", "4057.85")]  # fmt: skip
    p.transactions = {
        "subplay": [
            # 23:30 UTC: the UTC day is the source_date, whatever the customer's local day
            renewal(tx, day, 23, day, _money("ARS", gross, comm, tax, net),
                    _money("USD", str(Decimal(gross) / 1000), "0.75", "0.87", "3.37"), "vpn_month:base")
            for tx, day, gross, comm, tax, net in ars
        ],
        "subapp": [
            renewal("2000000111", "2026-01-02", 8, "2026-01-09", _money("USD", "0", "0", "0", "0"),
                    _money("USD", "0", "0", "0", "0"), "vpn_week"),
            renewal("2000000112", "2026-01-09", 8, "2026-01-16",
                    _money("USD", "4.99", "0.75", "0.37", "3.87"),
                    _money("USD", "4.99", "0.75", "0.37", "3.87"), "vpn_week"),
        ],
        # a web store has no transactions endpoint: the connector never asks
        "substripe": [renewal("in_stripe_1", "2026-01-05", 9, "2026-02-05", _money("EUR", "9", "0", "0", "9"),
                              _money("USD", "9.8", "0", "0", "9.8"), "vpn_web")],
    }  # fmt: skip
    p.events = {
        "ar-user": [
            customer_event("evt-ar-1", "INITIAL_PURCHASE", "2025-11-14", 23, period_type="NORMAL"),
            customer_event("evt-ar-2", "RENEWAL", "2025-12-14", 23, period_type="NORMAL"),
        ],
        "us-user": [
            customer_event("evt-us-1", "INITIAL_PURCHASE", "2026-01-02", 8, period_type="TRIAL"),
            customer_event("evt-us-2", "RENEWAL", "2026-01-09", 8, is_trial_conversion=True),
        ],
        "web-user": [],
    }
    return p


class Clock:
    def __init__(self) -> None:
        self.now = datetime(2026, 1, 21, 3, tzinfo=UTC)

    def __call__(self) -> datetime:
        self.now += timedelta(minutes=10)
        return self.now


async def scan(api: FakeRevenueCatApi, writer: LakeWriter) -> RevenueCatConnector:
    connector = RevenueCatConnector(CREDENTIAL, transport=api)
    await connector.pull_to_lake(make_client(connector.egress_domains, api), writer, PROJECT)
    return connector


def build(tmp: Path) -> duckdb.DuckDBPyConnection:
    target = tmp / "mia.duckdb"
    target.unlink(missing_ok=True)
    rebuild_checked(tmp / "lake", target, load_models(models_dir()), load_catalog(catalog_dir()), SNAPSHOT)
    return duckdb.connect(str(target), read_only=True)


TX_SQL = (
    "SELECT observation_source, transaction_id, store_transaction_id, currency, CAST(price AS VARCHAR), "
    "CAST(price_usd AS VARCHAR), CAST(proceeds AS VARCHAR), store, country, environment, product_id, "
    "source_date, project_id FROM core.transactions ORDER BY transaction_id"
)


async def test_rest_subscription_transactions_reach_core_transactions(tmp_path: Path) -> None:
    api = FakeRevenueCatApi([world()], page_size=100)
    writer = LakeWriter(tmp_path / "lake", clock=Clock())
    await scan(api, writer)

    # the connector asks for the transactions of the App Store and Play Store subscriptions only
    asked = sorted(u.removeprefix("https://api.revenuecat.com") for u in api.seen if "/transactions" in u)
    assert asked == [
        f"/v2/projects/{PROJECT}/subscriptions/subapp/transactions?limit=100&sort=purchased_at",
        f"/v2/projects/{PROJECT}/subscriptions/subplay/transactions?limit=100&sort=purchased_at",
    ]
    assert sum(1 for u in api.seen if u.split("?")[0].endswith("/events")) == 3

    with build(tmp_path) as conn:
        rows = conn.execute(TX_SQL).fetchall()
        day = date.fromisoformat
        assert rows == [
            ("rest", "2000000111", "2000000111", "USD", "0.000000000", "0.000000000", "0.000000000",
             "app_store", "US", "production", "prodi", day("2026-01-02"), "prj-vpn"),
            ("rest", "2000000112", "2000000112", "USD", "4.990000000", "4.990000000", "3.870000000",
             "app_store", "US", "production", "prodi", day("2026-01-09"), "prj-vpn"),
            ("rest", "GPA.1111-0001", "GPA.1111-0001", "ARS", "4999.000000000", "4.999000000",
             "3381.400000000", "play_store", "AR", "production", "prodp", day("2025-11-14"), "prj-vpn"),
            ("rest", "GPA.1111-0001..0", "GPA.1111-0001..0", "ARS", "4999.000000000", "4.999000000",
             "3381.400000000", "play_store", "AR", "production", "prodp", day("2025-12-14"), "prj-vpn"),
            ("rest", "GPA.1111-0001..1", "GPA.1111-0001..1", "ARS", "5999.000000000", "5.999000000",
             "4057.850000000", "play_store", "AR", "production", "prodp", day("2026-01-13"), "prj-vpn"),
        ]  # fmt: skip
        # the web-store subscription's revenue stays in its total, never a transaction
        assert conn.execute("SELECT count(*) FROM core.transactions WHERE store = 'stripe'").fetchall() == [
            (0,)
        ]
        assert conn.execute(
            "SELECT copy_id, resolution FROM link.transaction_xref "
            "WHERE copy_source = 'revenuecat_rest_subscription_transaction' ORDER BY copy_id"
        ).fetchall() == [(r[1], "single") for r in rows]
        # one row per event id, mapped to the common type; RevenueCat's own type is kept
        assert conn.execute(
            "SELECT event_id, event_type, raw_event_type, user_key, period_type, occurred_at, source_date "
            "FROM core.revenue_events WHERE observation_source = 'rest' ORDER BY event_id"
        ).fetchall() == [
            ("evt-ar-1", "initial_purchase", "INITIAL_PURCHASE", "ar-user", "NORMAL",
             datetime(2025, 11, 14, 23, tzinfo=UTC), day("2025-11-14")),
            ("evt-ar-2", "renewal", "RENEWAL", "ar-user", "NORMAL", datetime(2025, 12, 14, 23, tzinfo=UTC),
             day("2025-12-14")),
            ("evt-us-1", "trial_start", "INITIAL_PURCHASE", "us-user", "TRIAL",
             datetime(2026, 1, 2, 8, tzinfo=UTC), day("2026-01-02")),
            ("evt-us-2", "trial_convert", "RENEWAL", "us-user", None, datetime(2026, 1, 9, 8, tzinfo=UTC),
             day("2026-01-09")),
        ]  # fmt: skip

    # a newer scan in which one renewal disappeared: the customer's newest read is its state (replace_scope)
    changed = world()
    changed.transactions["subplay"] = changed.transactions["subplay"][:2]
    changed.events["ar-user"] = changed.events["ar-user"][:1]
    await scan(FakeRevenueCatApi([changed], page_size=100), writer)
    with build(tmp_path) as conn:
        assert [r[1] for r in conn.execute(TX_SQL).fetchall()] == [
            "2000000111", "2000000112", "GPA.1111-0001", "GPA.1111-0001..0"
        ]  # fmt: skip
        assert conn.execute(
            "SELECT event_id FROM core.revenue_events WHERE observation_source = 'rest' ORDER BY event_id"
        ).fetchall() == [("evt-ar-1",), ("evt-us-1",), ("evt-us-2",)]
        # the retracted renewal is still in the versions, closed at the newer read
        assert conn.execute(
            "SELECT count(*) FROM hist.transactions_versions WHERE transaction_id = 'GPA.1111-0001..1' "
            "AND valid_to <> 'infinity'"
        ).fetchall() == [(1,)]


async def test_an_event_the_webhook_also_delivered_is_one_row(tmp_path: Path) -> None:
    writer = LakeWriter(tmp_path / "lake", clock=Clock())
    await scan(FakeRevenueCatApi([world()], page_size=100), writer)
    hook: dict[str, Any] = dict.fromkeys(WEBHOOK_SCHEMA.names)
    hook.update(event_id="evt-us-2", event_type="RENEWAL", app_user_id="us-user", is_trial_conversion=True,
                occurred_at=datetime(2026, 1, 9, 8, tzinfo=UTC), source_date=date(2026, 1, 9),
                source_tz="UTC", transaction_id="2000000112")  # fmt: skip
    meta = PullMeta(source="revenuecat", stream="webhook_events", account_id=PROJECT, api_version="v2")
    writer.write_pull(meta, WEBHOOK_SCHEMA, [pa.RecordBatch.from_pylist([hook], schema=WEBHOOK_SCHEMA)])
    with build(tmp_path) as conn:
        assert conn.execute(
            "SELECT event_id, observation_source FROM core.revenue_events WHERE event_id LIKE 'evt-us-%' "
            "ORDER BY event_id"
        ).fetchall() == [("evt-us-1", "rest"), ("evt-us-2", "webhook")]


async def test_the_budget_counts_events_and_transactions_requests(tmp_path: Path) -> None:
    # four requests per customer (subscriptions, purchases, attributes, events) plus one per App Store or
    # Play Store subscription, plus the list page and the apps and products lists
    assert budget.full_scan_requests(3, 2) == 1 + 3 * 4 + 2 + 2
    api = FakeRevenueCatApi([world()], page_size=100)
    connector = RevenueCatConnector(CREDENTIAL, transport=api)
    await connector.scan_project(make_client(connector.egress_domains, api), PROJECT)
    assert len(api.seen) == budget.full_scan_requests(3, 2)

    # the history counts each customer's store subscriptions for the next night's plan
    writer = LakeWriter(tmp_path / "lake", clock=Clock())
    await scan(FakeRevenueCatApi([world()], page_size=100), writer)
    history = budget.read_history(tmp_path / "lake", "revenuecat", PROJECT)
    assert {cid: read.store_subscriptions for cid, read in history.items()} == {
        "ar-user": 1, "us-user": 1, "web-user": 0
    }  # fmt: skip
    # the plan takes them off the bounded night's reads
    plain = budget.plan_scan(1_000_000, 8.0)
    loaded = budget.plan_scan(1_000_000, 8.0, store_subscriptions=40_000)
    assert loaded.read_limit == plain.read_limit - 10_000
    assert loaded.estimated_seconds == pytest.approx(plain.estimated_seconds + 40_000 / 8.0)


def test_the_transactions_stream_says_where_rest_transactions_come_from() -> None:
    connection = ConnectionFacts("conn-rc", credential_fields=frozenset({"secret_key"}))
    reason = RevenueCatConnector().plannable("transactions", connection)
    assert reason == (
        "no export bucket: subscription renewals come from the REST subscription transactions read (App "
        "Store and Play Store only); an export bucket adds renewal_number, refunded_at, offer and tax columns"
    )
    for stream in ("subscription_transactions", "customer_events"):
        assert RevenueCatConnector().plannable(stream, connection) == "comes with the nightly customers scan"
