# SPDX-License-Identifier: AGPL-3.0-only

"""Acceptance test for P14.28: App Store introductory offers are pulled.

- The ``price_schedules`` snapshot also reads ``/v1/subscriptions/{id}/introductoryOffers`` (with the
  territory and the subscription price point included) once per auto-renewable subscription and writes each
  offer as a raw row: offer id, Apple's offer mode, duration enum and number of periods, the territory, and
  the price point's customer price and proceeds when the offer has one (a free trial has none).
- ``hist.product_prices`` maps them to the offer columns Play offer phases use: offer_phase 0, phase_duration
  translated from Apple's enum as stated (an unknown value is kept raw, never guessed), phase_recurrence_count
  = numberOfPeriods, phase_pricing 'free' for FREE_TRIAL and 'price' otherwise; price as Apple states it.
- Promotional offers, offer codes and win-back offers are not pulled; the catalog and meta.capabilities say
  so.
"""

from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import duckdb
import pyarrow.parquet as pq
import pytest

from mia.connectors.app_store_connect import AppStoreConnectConnector
from mia.connectors.app_store_connect.config import AUTO_RENEWABLE, intro_offer_rows
from mia.connectors.app_store_connect.connector import CAPABILITIES
from mia.connectors.app_store_connect.fake import (
    FakeAppStoreConnectApi,
    FakeTeam,
    docs_credential,
    docs_key,
    docs_sample,
    intro_offer,
    price,
)
from mia.connectors.base import RequestRejected, make_client
from mia.connectors.base.errors import REQUEST_REJECTED, error_kind
from mia.lake.manifest import LakeIndex
from mia.lake.writer import LakeWriter
from mia.state.projects import Binding, Connection, Project, ProjectSnapshot
from mia.warehouse.catalog import catalog_dir, load_catalog
from mia.warehouse.graph import load_models, models_dir
from mia.warehouse.raw import rebuild_warehouse

NOW = datetime(2026, 1, 10, 18, 0, tzinfo=UTC)
MAGIC_WEATHER, POCKET_SKY = "1584931234", "1601234567"
SNAPSHOT = ProjectSnapshot(
    projects=(
        Project("prj-weather", "MagicWeather", (), None, None, datetime(2026, 1, 1, tzinfo=UTC)),
        Project("prj-other", "PocketSky", (), None, None, datetime(2026, 1, 1, tzinfo=UTC)),
    ),
    connections=(
        Connection("conn-asc", "app_store_connect", "account", None, "App Store Connect", "active", None),
    ),
    bindings=(
        Binding("prj-weather", "conn-asc", "app_store_connect", "store_app", MAGIC_WEATHER, "manual"),
        Binding("prj-other", "conn-asc", "app_store_connect", "store_app", POCKET_SKY, "manual"),
    ),
)


class Clock:
    def __init__(self) -> None:
        self.now = NOW

    def __call__(self) -> datetime:
        self.now += timedelta(hours=1)
        return self.now


def team_with_offers() -> FakeTeam:
    """MagicWeather with a second subscription ``sub-1`` that has a free week in the USA and three months
    of pay-as-you-go in Türkiye."""
    team = docs_sample()
    team.subscription_groups[MAGIC_WEATHER][0]["subscriptions"].append(
        {
            "id": "sub-1",
            "productId": "mw_premium_yearly",
            "prices": [price("sp-9", "USA", "USD", "spp-usa-4999", "49.99", "34.99")],
            "introductoryOffers": [
                intro_offer("io-usa-trial", "USA", "FREE_TRIAL", "ONE_WEEK", 1, currency="USD",
                            start="2026-01-01"),
                intro_offer("io-tur-payg", "TUR", "PAY_AS_YOU_GO", "ONE_MONTH", 3, currency="TRY",
                            point="spp-tur-4999", customer="49.99", proceeds="35.30"),
            ],
        }
    )  # fmt: skip
    return team


def setup(team: FakeTeam) -> tuple[AppStoreConnectConnector, FakeAppStoreConnectApi, Any]:
    key = docs_key()
    api = FakeAppStoreConnectApi(team=team, public_key=key.public_key())
    connector = AppStoreConnectConnector(docs_credential(key), transport=api, now=lambda: NOW)
    return connector, api, make_client(connector.egress_domains, api)


def build(data_dir: Path) -> duckdb.DuckDBPyConnection:
    target = data_dir / "mia.duckdb"
    rebuild_warehouse(
        data_dir / "lake", target, load_models(models_dir()), load_catalog(catalog_dir()), SNAPSHOT
    )
    return duckdb.connect(str(target), read_only=True)


async def test_introductory_offers_become_offer_rows(tmp_path: Path) -> None:
    connector, api, client = setup(team_with_offers())
    writer = LakeWriter(tmp_path / "lake", clock=Clock())
    record = await connector.pull_price_schedules_to_lake(client, writer)
    assert record.status == "written"
    # one introductoryOffers call per auto-renewable subscription, with the territory and price point
    offer_calls = [u for u in api.seen if urlsplit(u).path.endswith("/introductoryOffers")]
    assert sorted(urlsplit(u).path for u in offer_calls) == [
        "/v1/subscriptions/1584939876/introductoryOffers",
        "/v1/subscriptions/sub-1/introductoryOffers",
    ]
    assert all("include=territory%2CsubscriptionPricePoint" in u for u in offer_calls)

    with build(tmp_path) as conn:
        rows = conn.execute(
            "SELECT offer_id, offer_phase, product_kind, country, phase_pricing, phase_duration, "
            "phase_recurrence_count, CAST(price AS VARCHAR), CAST(proceeds AS VARCHAR), currency, "
            "price_point_id, source_start_date, project_id FROM hist.product_prices "
            "WHERE source = 'app_store_connect' AND product_id = 'mw_premium_yearly' "
            "AND offer_id IS NOT NULL ORDER BY offer_id"
        ).fetchall()
        assert rows == [
            ("io-tur-payg", 0, AUTO_RENEWABLE, "TR", "price", "P1M", 3, "49.990000000", "35.300000000",
             "TRY", "spp-tur-4999", None, "prj-weather"),
            ("io-usa-trial", 0, AUTO_RENEWABLE, "US", "free", "P1W", 1, None, None, None, None,
             date(2026, 1, 1), "prj-weather"),
        ]  # fmt: skip
        # the base prices keep no offer columns
        assert conn.execute(
            "SELECT count(*) FROM hist.product_prices WHERE source = 'app_store_connect' "
            "AND offer_id IS NULL AND (offer_phase IS NOT NULL OR phase_pricing IS NOT NULL)"
        ).fetchone() == (0,)
        assert conn.execute(
            "SELECT count(*) FROM hist.product_prices WHERE source = 'app_store_connect' AND offer_id IS NULL"
        ).fetchone() == (7,)


async def test_an_unknown_duration_is_kept_as_apple_states_it(tmp_path: Path) -> None:
    team = team_with_offers()
    sub = team.subscription_groups[MAGIC_WEATHER][0]["subscriptions"][1]
    sub["introductoryOffers"] = [intro_offer("io-new", "USA", "FREE_TRIAL", "FOUR_WEEKS", 1, currency="USD")]
    connector, _, client = setup(team)
    await connector.pull_price_schedules_to_lake(client, LakeWriter(tmp_path / "lake", clock=Clock()))
    with build(tmp_path) as conn:
        assert conn.execute(
            "SELECT phase_duration FROM hist.product_prices WHERE offer_id = 'io-new'"
        ).fetchall() == [("FOUR_WEEKS",)]


def test_offer_rows_carry_apple_values_without_a_price_for_a_free_trial() -> None:
    page = {
        "data": [
            {"type": "subscriptionIntroductoryOffers", "id": "io-1",
             "attributes": {"duration": "THREE_DAYS", "offerMode": "FREE_TRIAL", "numberOfPeriods": 1,
                            "startDate": None, "endDate": "2026-03-01"},
             "relationships": {"territory": {"data": {"type": "territories", "id": "DEU"}},
                               "subscriptionPricePoint": {"data": None}}},
        ],
        "included": [{"type": "territories", "id": "DEU", "attributes": {"currency": "EUR"}}],
    }  # fmt: skip
    [row] = intro_offer_rows(page, app_id=MAGIC_WEATHER, product_id="p")
    assert row["offer_id"] == "io-1"
    assert (row["offer_mode"], row["offer_duration"], row["offer_periods"]) == ("FREE_TRIAL", "THREE_DAYS", 1)
    assert (row["territory"], row["customer_price"], row["currency"]) == ("DEU", None, None)
    assert row["end_date"] == date(2026, 3, 1)
    assert row["product_kind"] == AUTO_RENEWABLE
    assert row["manual"] is None


def test_promotional_offers_are_declared_unavailable() -> None:
    by_type = {c["question_type"]: c for c in CAPABILITIES}
    assert by_type["introductory_offer_config"]["status"] == "available"
    promo = by_type["promotional_offer_config"]
    assert promo["status"] == "unavailable"
    assert all(word in promo["reason"] for word in ("promotional offers", "offer codes", "win-back"))
    pitfalls = " ".join(load_catalog(catalog_dir())["hist.product_prices"].pitfalls)
    assert "introductory offers only" in pitfalls


async def test_every_page_of_introductory_offers_is_read(tmp_path: Path) -> None:
    """Check fix: the offers follow ``links.next`` (201 offers, a page holds 200)."""
    team = team_with_offers()
    sub = team.subscription_groups[MAGIC_WEATHER][0]["subscriptions"][1]
    sub["introductoryOffers"] = [
        intro_offer(f"io-{n:03d}", f"T{n:02d}", "FREE_TRIAL", "ONE_WEEK", 1, currency="USD")
        for n in range(201)
    ]
    connector, api, client = setup(team)
    await connector.pull_price_schedules_to_lake(client, LakeWriter(tmp_path / "lake", clock=Clock()))
    calls = [u for u in api.seen if urlsplit(u).path == "/v1/subscriptions/sub-1/introductoryOffers"]
    assert len(calls) == 2
    assert "cursor=200" in calls[1]
    with build(tmp_path) as conn:
        assert conn.execute(
            # the synthetic territories T00..T200 are no ISO codes: country is NULL, Apple's code
            # stays in country_reported (P15.23)
            "SELECT count(DISTINCT offer_id), count(DISTINCT country_reported) FROM hist.product_prices "
            "WHERE product_id = 'mw_premium_yearly' AND offer_id IS NOT NULL"
        ).fetchone() == (201, 201)


async def test_a_404_on_one_subscriptions_offers_keeps_the_rest_and_stops_the_stream(tmp_path: Path) -> None:
    """Check fix: a 404 on one subscription's introductoryOffers no longer drops the whole snapshot. The other
    subscriptions' prices and offers are written (``complete = false``: a snapshot missing offers is never
    published, V-02) and the stream stops with a request error that names the app in the shared skip text."""
    team = team_with_offers()
    subs = team.subscription_groups[MAGIC_WEATHER][0]["subscriptions"]
    subs[0]["introductoryOffers"] = [intro_offer("io-monthly", "USA", "FREE_TRIAL", "THREE_DAYS", 1,
                                                 currency="USD")]  # fmt: skip
    subs[1]["introductoryOffers"] = None  # 404
    connector, _, client = setup(team)
    lake = tmp_path / "lake"
    with pytest.raises(RequestRejected) as caught:
        await connector.pull_price_schedules_to_lake(client, LakeWriter(lake, clock=Clock()))
    assert error_kind(caught.value) == REQUEST_REJECTED
    assert caught.value.status == 404
    assert f"1 of 2 app(s) skipped ({MAGIC_WEATHER})" in str(caught.value)
    assert "introductory offers" in str(caught.value)
    [record] = [r for r in LakeIndex.read(lake).pulls if r.stream == "price_schedules"]
    assert not record.complete
    rows = pq.read_table(lake / record.files[0].path).to_pylist()
    assert {r["offer_id"] for r in rows if r["offer_id"]} == {"io-monthly"}
    assert {r["product_id"] for r in rows if r["offer_id"] is None} >= {
        "mw_premium_monthly",
        "mw_premium_yearly",
    }


async def test_an_unbound_apps_offers_404_keeps_its_price_rows_in_a_complete_snapshot(
    tmp_path: Path,
) -> None:
    """P14 review r1: an app bound to no project whose introductory offers answer 404 is left out of the
    stop (P14.04), but its successfully read price rows stay in the complete snapshot, so hist never ends
    and re-opens its prices (false price history)."""
    team = team_with_offers()
    subs = team.subscription_groups[MAGIC_WEATHER][0]["subscriptions"]
    subs[1]["introductoryOffers"] = None  # 404
    connector, _, client = setup(team)
    lake = tmp_path / "lake"
    record = await connector.pull_price_schedules_to_lake(client, LakeWriter(lake, clock=Clock()), bound=())
    assert record.complete
    rows = pq.read_table(lake / record.files[0].path).to_pylist()
    assert {r["product_id"] for r in rows if r["offer_id"] is None} >= {
        "mw_premium_monthly",
        "mw_premium_yearly",
    }
