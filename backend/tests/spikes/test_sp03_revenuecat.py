# SPDX-License-Identifier: AGPL-3.0-only

"""Acceptance test for P4.01 (SP-03 RevenueCat, ADR-0032).

- The export mapping lists every official Transactions column once; a column marked ``kept`` is in the raw
  schema the parser writes, a ``gap`` column is not (so a parser change must update the mapping and the
  ADR), and every ``core.transactions.<col>`` target is a column ``core.transactions`` really has. Since
  P4.20 every official column is kept, and the four useful former gaps reach ``core.transactions``.
- The scan request model equals the requests ``RevenueCatConnector.scan`` sends to the fake API, and the
  budget's ``full_scan_requests`` (four a customer plus one per store subscription since P14.11).
- The duration estimates behind ADR-0032: at the measured round trip the as-built scan misses the
  "100k customers < 6 h" criterion, and even at the declared pace 1M customers do not fit a night.
- The probe sends GET requests only and reports no customer id or attribute value.
"""

import asyncio
import json
import math
from pathlib import Path

import pytest

from mia.connectors.base import Request, Response
from mia.connectors.revenuecat.budget import full_scan_requests
from mia.connectors.revenuecat.connector import PAGE_LIMIT
from mia.connectors.revenuecat.export import TRANSACTIONS_SCHEMA
from mia.connectors.revenuecat.fake import FakeRevenueCatApi
from spikes.sp03 import (
    ATTRIBUTION_KEYS,
    CRITERION_CUSTOMERS,
    CRITERION_SECONDS,
    EXPORT_COLUMNS,
    GAP,
    KEPT,
    count_scan_requests,
    estimates,
    probe,
    scan_requests,
    scan_seconds,
    synthetic_project,
)

REPO = Path(__file__).resolve().parents[3]
MEASURED_LATENCY = 0.348  # mean round trip of 600 per-customer requests, PX v4 project, 2026-11-04
PILOT_CUSTOMERS = 196_000  # every customer page of the PX v4 project listed on 2026-11-04
RAW_ONLY = {"source_date", "source_tz", "export_file", "source_revision"}
P420_SURFACED = ("effective_end_time", "country_source", "product_display_name", "auto_resume_time")


def test_every_official_column_is_mapped_once() -> None:
    names = [c.name for c in EXPORT_COLUMNS]
    assert len(names) == len(set(names)) == 46
    assert {c.status for c in EXPORT_COLUMNS} <= {KEPT, GAP}
    assert all(c.origin == "docs" for c in EXPORT_COLUMNS)


def test_kept_and_gap_match_the_parser() -> None:
    raw = set(TRANSACTIONS_SCHEMA.names) - RAW_ONLY
    kept = {c.name for c in EXPORT_COLUMNS if c.status == KEPT}
    gaps = {c.name for c in EXPORT_COLUMNS if c.status == GAP}
    assert kept == raw
    assert not gaps & raw
    assert gaps == set()  # P4.20 kept the nine columns SP-03 found dropped
    targets = {c.name: c.target for c in EXPORT_COLUMNS}
    assert {n: targets[n] for n in P420_SURFACED} == {n: f"core.transactions.{n}" for n in P420_SURFACED}


def test_core_targets_exist() -> None:
    sql = (REPO / "warehouse/sql/core/transactions.sql").read_text()
    for column in EXPORT_COLUMNS:
        if column.status == KEPT and column.target.startswith("core.transactions."):
            target = column.target.removeprefix("core.transactions.")
            assert f"AS {target}," in sql, column


def test_attribution_keys_are_the_documented_list() -> None:
    doc = (REPO / "docs/connectors/revenuecat.md").read_text()
    assert len(ATTRIBUTION_KEYS) == 15
    for key in ATTRIBUTION_KEYS:
        assert f"`{key}`" in doc


@pytest.mark.parametrize("customers", [0, 1, PAGE_LIMIT, 250])
def test_request_model_matches_the_connector(customers: int) -> None:
    assert asyncio.run(count_scan_requests(customers)) == scan_requests(customers)


@pytest.mark.parametrize(("customers", "subscribers"), [(1, 1), (PAGE_LIMIT, 7), (250, 250)])
def test_request_model_counts_each_store_subscription(customers: int, subscribers: int) -> None:
    # P14.11: four requests a customer (subscriptions, purchases, attributes, events) plus one transactions
    # request per App Store or Play Store subscription; a web-store subscription adds none.
    sent = asyncio.run(count_scan_requests(customers, store_subscribers=subscribers, web_subscribers=1))
    assert sent == scan_requests(customers, store_subscriptions=subscribers)
    assert sent == full_scan_requests(customers, subscribers)
    assert scan_requests(customers, store_subscriptions=subscribers) == (
        math.ceil(customers / PAGE_LIMIT) + 4 * customers + subscribers + 2
    )


def test_duration_estimates() -> None:
    rows = {r["customers"]: r for r in estimates(MEASURED_LATENCY)}
    # SP-03 measured three requests a customer (100k: 301,002 requests, 29.1 h as built, 10.5 h at the
    # declared pace); P14.11 added each customer's events, so the as-built model is four.
    assert scan_requests(100_000) == 401_002
    assert rows[10_000]["sequential_hours"] == pytest.approx(3.9, abs=0.1)
    assert rows[100_000]["sequential_hours"] == pytest.approx(38.8, abs=0.1)
    assert rows[100_000]["at_rate_limit_hours"] == pytest.approx(13.9, abs=0.1)
    assert rows[1_000_000]["at_rate_limit_hours"] == pytest.approx(139.2, abs=0.1)
    # the criterion fails as built and at the declared pace; the fallback in ADR-0032 applies
    assert scan_seconds(CRITERION_CUSTOMERS, MEASURED_LATENCY) > CRITERION_SECONDS
    assert scan_seconds(CRITERION_CUSTOMERS, 0.0) > CRITERION_SECONDS
    assert scan_seconds(1_000_000, 0.0) > 24 * 3600
    # the pilot project itself does not fit a night even at the declared pace
    assert scan_requests(PILOT_CUSTOMERS) == 785_962
    assert scan_seconds(PILOT_CUSTOMERS, MEASURED_LATENCY) / 3600 == pytest.approx(75.9, abs=0.1)
    assert scan_seconds(PILOT_CUSTOMERS, 0.0) / 3600 == pytest.approx(27.2, abs=0.1)
    # three requests in flight reach the declared pace at the measured round trip
    assert scan_seconds(CRITERION_CUSTOMERS, MEASURED_LATENCY, concurrency=3) == scan_seconds(
        CRITERION_CUSTOMERS, 0.0
    )


def test_probe_is_read_only_and_reports_no_ids_or_values() -> None:
    project = synthetic_project(5, "projprobe")
    project.attributes = {
        "c0000000": [
            {"object": "customer.attribute", "name": "$mediaSource", "value": "secret-net", "updated_at": 0}
        ],
        "c0000001": [
            {"object": "customer.attribute", "name": "$email", "value": "a@b.example", "updated_at": 0}
        ],
    }
    api = FakeRevenueCatApi([project], page_size=2)
    methods: list[str] = []

    async def recording(request: Request) -> Response:
        methods.append(request.method)
        return await api(request)

    result = asyncio.run(probe("projprobe", "sk_sp03fakekey", sample=3, max_pages=10, transport=recording))
    assert set(methods) == {"GET"}
    assert all(h.get("Authorization") for h in api.headers_seen)
    assert len(api.seen) == 1 + 3 + 3 * 3  # overview (404 here, noted), three pages, three customers
    assert result["customers_listed"] == 5
    assert result["list_complete"] is True
    assert result["sampled_customers"] == 3
    assert result["attribute_names"] == {"$email": 1, "$mediaSource": 1}
    assert result["customers_with_attribution"] == 1
    text = json.dumps(result, default=str)
    for leaked in ("c000000", "secret-net", "a@b.example", "sk_sp03"):
        assert leaked not in text
