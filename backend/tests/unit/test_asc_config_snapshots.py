# SPDX-License-Identifier: AGPL-3.0-only

"""Acceptance test for P7.11 (owner decision KR4): App Store Connect price schedules and builds.

- The connector declares ``price_schedules`` and ``builds`` (full snapshots, kept in full: ``append``) with
  the columns P7.05 declared for them; ``mia.warehouse.config_streams`` no longer stands in for them.
- ``price_schedules``: every price entry of the team's in-app purchases (manual and automatic) and
  subscriptions, with Apple's price point, customer price, proceeds and the territory's currency; one pull
  per account; an unchanged snapshot writes nothing (V-08); a key without the App Manager role is
  ``PermissionMissing`` naming it and writes nothing.
- ``builds``: every build with its versions and states; ``repo_commit`` only from the Xcode Cloud run that
  made the build, never matched by version or date (V-07).
- Empty to filled: ``hist.product_prices`` and ``hist.app_builds`` are empty before the first pull, carry
  the snapshot's rows (project from the ``store_app`` binding) after it, and a price change closes the old
  version.
"""

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import duckdb
import pytest

from mia.connectors.app_store_connect import RAW_SCHEMAS, AppStoreConnectConnector
from mia.connectors.app_store_connect.config import (
    AUTO_RENEWABLE,
    BUILDS_SCHEMA,
    PRICE_SCHEDULES_SCHEMA,
    price_rows,
)
from mia.connectors.app_store_connect.fake import (
    FakeAppStoreConnectApi,
    FakeTeam,
    docs_credential,
    docs_key,
    docs_sample,
    price,
)
from mia.connectors.base import BadResponse, PermissionMissing, make_client
from mia.connectors.base.spec import Cursor, ReplacementMode
from mia.lake.writer import LakeWriter
from mia.state.projects import Binding, Connection, Project, ProjectSnapshot
from mia.warehouse.catalog import catalog_dir, load_catalog
from mia.warehouse.config_streams import PENDING_RAW_SCHEMAS
from mia.warehouse.graph import load_models, models_dir
from mia.warehouse.raw import declared_raw_schemas, rebuild_warehouse

NOW = datetime(2026, 1, 10, 18, 0, tzinfo=UTC)
MAGIC_WEATHER, POCKET_SKY = "1584931234", "1601234567"
VENDOR = "85012345"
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
SHA_310 = "9fceb02d0ae598e95dc970b74767f19372d61af8"
SHA_312 = "a1b2c3d4e5f60718293a4b5c6d7e8f9012345678"


class Clock:
    def __init__(self) -> None:
        self.now = NOW

    def __call__(self) -> datetime:
        self.now += timedelta(hours=1)
        return self.now


def setup(
    team: FakeTeam | None = None, **fake: object
) -> tuple[AppStoreConnectConnector, FakeAppStoreConnectApi, Any]:
    key = docs_key()
    api = FakeAppStoreConnectApi(team=team or docs_sample(), public_key=key.public_key(), **fake)  # type: ignore[arg-type]
    connector = AppStoreConnectConnector(docs_credential(key), transport=api, now=lambda: NOW)
    return connector, api, make_client(connector.egress_domains, api)


def query(url: str) -> dict[str, str]:
    return {k: v[0] for k, v in parse_qs(urlsplit(url).query).items()}


def build(data_dir: Path) -> duckdb.DuckDBPyConnection:
    target = data_dir / "mia.duckdb"
    rebuild_warehouse(
        data_dir / "lake", target, load_models(models_dir()), load_catalog(catalog_dir()), SNAPSHOT
    )
    return duckdb.connect(str(target), read_only=True)


# --- declaration -------------------------------------------------------------------------------------------


def test_streams_are_declared_by_the_connector_with_the_p705_columns() -> None:
    spec = AppStoreConnectConnector().spec
    for name, schema in (("price_schedules", PRICE_SCHEDULES_SCHEMA), ("builds", BUILDS_SCHEMA)):
        stream = spec.stream(name)
        assert stream.cursor is Cursor.FULL_SNAPSHOT
        # every snapshot stays: the hist model dates each change at the first snapshot that showed it
        assert stream.replacement.mode is ReplacementMode.APPEND
        assert "App Manager role" in stream.caveats
        assert RAW_SCHEMAS[name] == schema
        assert f"app_store_connect__{name}" not in PENDING_RAW_SCHEMAS
        assert declared_raw_schemas()[f"app_store_connect__{name}"] == schema
    assert PRICE_SCHEDULES_SCHEMA.names == [
        "app_id", "product_id", "product_kind", "territory", "price_point_id", "customer_price", "proceeds",
        "currency", "start_date", "end_date", "manual",
        # P14.28: introductory offers are rows of the same snapshot (additive columns)
        "offer_id", "offer_mode", "offer_duration", "offer_periods",
    ]  # fmt: skip
    assert BUILDS_SCHEMA.names == [
        "app_id", "platform", "version_string", "build_number", "uploaded_at", "processing_state",
        "release_state", "released_at", "repo_commit",
    ]  # fmt: skip
    assert "App Manager role" in str(spec.auth.notice)


# --- price schedules ---------------------------------------------------------------------------------------


async def test_price_schedules_read_every_entry_with_its_point_and_currency(tmp_path: Path) -> None:
    connector, api, client = setup()
    writer = LakeWriter(tmp_path / "lake", clock=Clock())
    record = await connector.pull_price_schedules_to_lake(client, writer)
    assert (record.status, record.rows, record.account_id) == ("written", 6, VENDOR)
    rows = await connector.price_schedules(client, connector._tokens_for(None), MAGIC_WEATHER)
    got = sorted(
        (r["product_id"], r["product_kind"], r["territory"], r["price_point_id"], r["customer_price"],
         r["proceeds"], r["currency"], r["start_date"], r["manual"])
        for r in rows
    )  # fmt: skip
    assert got == [
        ("mw_premium_monthly", AUTO_RENEWABLE, "DEU", "spp-deu-999", Decimal("9.99"), Decimal("7.05"), "EUR",
         None, None),
        ("mw_premium_monthly", AUTO_RENEWABLE, "USA", "spp-usa-1299", Decimal("12.99"), Decimal("9.09"),
         "USD", date(2026, 2, 1), None),
        ("mw_premium_monthly", AUTO_RENEWABLE, "USA", "spp-usa-999", Decimal("9.99"), Decimal("6.99"), "USD",
         date(2025, 6, 1), None),
        ("mw_remove_ads", "NON_CONSUMABLE", "DEU", "pp-deu-299", Decimal("2.99"), Decimal("2.11"), "EUR",
         None, False),
        ("mw_remove_ads", "NON_CONSUMABLE", "TUR", "pp-tur-99", Decimal("99.99"), Decimal("70.62"), "TRY",
         None, False),
        ("mw_remove_ads", "NON_CONSUMABLE", "USA", "pp-usa-299", Decimal("2.99"), Decimal("2.54"), "USD",
         None, True),
    ]  # fmt: skip
    prices = [u for u in api.seen if "/prices" in u or "Prices" in u]
    assert prices
    assert all(
        query(u)["include"] in ("inAppPurchasePricePoint,territory", "subscriptionPricePoint,territory")
        for u in prices
    )
    # the same snapshot again writes nothing (V-08)
    again = await connector.pull_price_schedules_to_lake(client, writer)
    assert again.status == "unchanged"


async def test_price_schedules_without_the_app_manager_role_write_nothing(tmp_path: Path) -> None:
    connector, _, client = setup(forbidden=frozenset({"inAppPurchasesV2"}))
    writer = LakeWriter(tmp_path / "lake", clock=Clock())
    with pytest.raises(PermissionMissing) as caught:
        await connector.pull_price_schedules_to_lake(client, writer)
    assert caught.value.permission == "App Manager role"
    assert not list((tmp_path / "lake").rglob("*.parquet"))


def test_a_price_without_its_included_point_or_an_inexact_amount_is_a_bad_response() -> None:
    item = {
        "type": "subscriptionPrices",
        "id": "sp-1",
        "attributes": {"startDate": "2026-01-01"},
        "relationships": {
            "subscriptionPricePoint": {"data": {"type": "subscriptionPricePoints", "id": "spp-1"}},
            "territory": {"data": {"type": "territories", "id": "USA"}},
        },
    }
    common: dict[str, Any] = {
        "app_id": MAGIC_WEATHER, "product_id": "p", "product_kind": AUTO_RENEWABLE,
        "price_type": "subscriptionPrices", "point_relationship": "subscriptionPricePoint", "manual": None,
    }  # fmt: skip
    with pytest.raises(BadResponse, match="lacks its included price point"):
        price_rows({"data": [item]}, **common)
    page = {
        "data": [item],
        "included": [
            {"type": "subscriptionPricePoints", "id": "spp-1",
             "attributes": {"customerPrice": "9.9900000001", "proceeds": "6.99"}},
            {"type": "territories", "id": "USA", "attributes": {"currency": "USD"}},
        ],
    }  # fmt: skip
    with pytest.raises(BadResponse, match="not an exact amount"):
        price_rows(page, **common)


# --- builds ------------------------------------------------------------------------------------------------


async def test_builds_carry_versions_states_and_only_the_xcode_cloud_commit(tmp_path: Path) -> None:
    connector, api, client = setup()
    writer = LakeWriter(tmp_path / "lake", clock=Clock())
    record = await connector.pull_builds_to_lake(client, writer)
    assert (record.status, record.rows) == ("written", 4)
    tokens = connector._tokens_for(None)
    rows = await connector.builds(client, tokens, MAGIC_WEATHER)
    assert [
        (r["build_number"], r["version_string"], r["platform"], r["processing_state"], r["release_state"],
         r["repo_commit"])
        for r in rows
    ] == [
        ("305", "3.2.0", "IOS", "VALID", "REPLACED_WITH_NEW_VERSION", None),  # uploaded from elsewhere
        ("310", "3.2.1", "IOS", "VALID", "READY_FOR_SALE", SHA_310),
        ("312", "3.3.0", "IOS", "PROCESSING", None, SHA_312),  # not attached to an App Store version yet
    ]  # fmt: skip
    assert rows[1]["uploaded_at"] == datetime(2026, 1, 2, 18, tzinfo=UTC)
    assert all(r["released_at"] is None for r in rows)
    build_queries = [query(u) for u in api.seen if urlsplit(u).path == "/v1/builds"]
    assert {q["filter[app]"] for q in build_queries} == {MAGIC_WEATHER, POCKET_SKY}
    assert all(q["include"] == "preReleaseVersion,appStoreVersion" for q in build_queries)
    # no Xcode Cloud product: the build names no commit and MIA guesses none (V-07)
    [sky] = await connector.builds(client, tokens, POCKET_SKY)
    assert (sky["version_string"], sky["build_number"], sky["repo_commit"]) == ("1.0", "1", None)


async def test_without_xcode_cloud_access_builds_are_still_read_without_commits() -> None:
    connector, _, client = setup(forbidden=frozenset({"ciProduct"}))
    rows = await connector.builds(client, connector._tokens_for(None), MAGIC_WEATHER)
    assert [r["build_number"] for r in rows] == ["305", "310", "312"]
    assert {r["repo_commit"] for r in rows} == {None}


async def test_a_build_matching_a_commit_only_by_version_gets_no_commit() -> None:
    team = docs_sample()
    # an Xcode Cloud run that names no build: its commit is not given to the build of the same version
    team.ci_products[MAGIC_WEATHER]["runs"] = [
        {"id": "run-50", "commitSha": "0123456789abcdef0123456789abcdef01234567", "builds": []}
    ]
    connector, _, client = setup(team)
    rows = await connector.builds(client, connector._tokens_for(None), MAGIC_WEATHER)
    assert {r["repo_commit"] for r in rows} == {None}


# --- connection test ---------------------------------------------------------------------------------------


async def test_connection_test_names_the_app_manager_role_when_prices_are_not_readable() -> None:
    key = docs_key()
    credential = docs_credential(key)
    ok = FakeAppStoreConnectApi(team=docs_sample(), public_key=key.public_key())
    card = AppStoreConnectConnector(transport=ok, now=lambda: NOW)
    message = (await card.test_connection(credential)).message
    assert message.endswith("Price schedules and builds are readable.")
    narrow = FakeAppStoreConnectApi(
        team=docs_sample(), public_key=key.public_key(), forbidden=frozenset({"inAppPurchasesV2"})
    )
    message = (
        await AppStoreConnectConnector(transport=narrow, now=lambda: NOW).test_connection(credential)
    ).message
    assert message.endswith(
        "Price schedules and builds are not readable (optional; needs the App Manager role)."
    )


# --- empty to filled ---------------------------------------------------------------------------------------


async def test_hist_tables_go_from_empty_to_filled_and_version_a_price_change(tmp_path: Path) -> None:
    with build(tmp_path) as conn:
        assert conn.execute("SELECT count(*) FROM hist.product_prices").fetchone() == (0,)
        assert conn.execute("SELECT count(*) FROM hist.app_builds").fetchone() == (0,)

    team = docs_sample()
    connector, _, client = setup(team)
    writer = LakeWriter(tmp_path / "lake", clock=Clock())
    first_prices = await connector.pull_price_schedules_to_lake(client, writer)
    first_builds = await connector.pull_builds_to_lake(client, writer)
    with build(tmp_path) as conn:
        assert conn.execute(
            "SELECT product_id, country, country_reported, CAST(price AS VARCHAR), "
            "CAST(proceeds AS VARCHAR), currency, source_start_date, manual, project_id, pull_id "
            "FROM hist.product_prices "
            "WHERE product_id = 'mw_remove_ads' ORDER BY country"
        ).fetchall() == [
            # P15.23: country is ISO 3166-1 alpha-2; Apple's alpha-3 territory stays in country_reported
            ("mw_remove_ads", "DE", "DEU", "2.990000000", "2.110000000", "EUR", None, False, "prj-weather",
             first_prices.pull_id),
            ("mw_remove_ads", "TR", "TUR", "99.990000000", "70.620000000", "TRY", None, False, "prj-weather",
             first_prices.pull_id),
            ("mw_remove_ads", "US", "USA", "2.990000000", "2.540000000", "USD", None, True, "prj-weather",
             first_prices.pull_id),
        ]  # fmt: skip
        assert conn.execute("SELECT count(*) FROM hist.product_prices").fetchone() == (6,)
        assert conn.execute(
            "SELECT store_app_ref, version, build, release_state, repo_commit, project_id, pull_id "
            "FROM hist.app_builds ORDER BY store_app_ref, build"
        ).fetchall() == [
            (MAGIC_WEATHER, "3.2.0", "305", "REPLACED_WITH_NEW_VERSION", None, "prj-weather",
             first_builds.pull_id),
            (MAGIC_WEATHER, "3.2.1", "310", "READY_FOR_SALE", SHA_310, "prj-weather", first_builds.pull_id),
            (MAGIC_WEATHER, "3.3.0", "312", None, SHA_312, "prj-weather", first_builds.pull_id),
            (POCKET_SKY, "1.0", "1", "READY_FOR_SALE", None, "prj-other", first_builds.pull_id),
        ]  # fmt: skip

    # the German price of the non-consumable changes; the next snapshot closes the old version
    purchase = team.in_app_purchases[MAGIC_WEATHER][0]
    purchase["automatic"][0] = price("iap-p2", "DEU", "EUR", "pp-deu-349", "3.49", "2.46")
    second = await connector.pull_price_schedules_to_lake(client, writer)
    assert second.status == "written"
    with build(tmp_path) as conn:
        versions = conn.execute(
            "SELECT price_point_id, valid_from, valid_to FROM hist.product_prices "
            "WHERE product_id = 'mw_remove_ads' AND country = 'DE' ORDER BY valid_from"
        ).fetchall()
        assert [v[0] for v in versions] == ["pp-deu-299", "pp-deu-349"]
        assert versions[0][2] == versions[1][1]
        assert versions[0][1] == first_prices.pulled_at
        assert versions[1][1] == second.pulled_at
        # the entries that did not change keep one open version
        assert conn.execute(
            "SELECT count(*) FROM hist.product_prices WHERE valid_to = 'infinity'::TIMESTAMPTZ"
        ).fetchone() == (6,)
