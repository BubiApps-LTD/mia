# SPDX-License-Identifier: AGPL-3.0-only

"""Acceptance test for P7.12 (owner decision KR4): Google Play base plan prices and track releases.

- The connector declares ``base_plan_prices`` and ``releases`` (full snapshots kept in full: ``append``);
  ``mia.warehouse.config_streams`` no longer stands in for them.
- ``base_plan_prices``: every regional price of the apps' subscription base plans, offer phases (with how
  Google states the phase's price: price, absolute or relative discount, free; no price is derived from a
  discount, U-01) and one-time product purchase options, exact decimals in the region's currency; one pull
  per developer account; an unchanged snapshot writes nothing (V-08); without the monetization read
  permission the pull is ``PermissionMissing`` naming it and writes nothing.
- ``releases``: every track release with its version codes, read inside an edit that is deleted and never
  committed; ``repo_commit`` is always NULL (Play names no commit, V-07).
- Empty to filled: ``hist.product_prices`` and ``hist.app_builds`` carry Play rows (project from the
  ``store_app`` binding) after the pulls, and a price change closes the old version.
"""

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import duckdb
import pytest

from mia.connectors.base import BadResponse, PermissionMissing, make_client
from mia.connectors.base.http import Request, Response
from mia.connectors.base.spec import Cursor, ReplacementMode
from mia.connectors.google_play import RAW_SCHEMAS, GooglePlayConnector
from mia.connectors.google_play.config import (
    BASE_PLAN_PRICES_SCHEMA,
    RELEASES_SCHEMA,
    money,
    offer_rows,
    release_rows,
)
from mia.connectors.google_play.connector import PERMISSION_MONETIZATION, PERMISSION_RELEASES
from mia.connectors.google_play.fake import (
    DOCS_ACCOUNT,
    MAGIC_WEATHER,
    POCKET_SKY,
    FakeDeveloper,
    FakeGooglePlayApi,
    docs_credential,
    docs_key,
    docs_sample,
)
from mia.connectors.google_play.fake import money as fake_money
from mia.lake.writer import LakeWriter
from mia.state.projects import Binding, Connection, Project, ProjectSnapshot
from mia.warehouse.catalog import catalog_dir, load_catalog
from mia.warehouse.config_streams import PENDING_RAW_SCHEMAS
from mia.warehouse.graph import load_models, models_dir
from mia.warehouse.raw import declared_raw_schemas, rebuild_warehouse

NOW = datetime(2026, 1, 10, 18, 0, tzinfo=UTC)
SNAPSHOT = ProjectSnapshot(
    projects=(
        Project("prj-weather", "MagicWeather", (), None, None, datetime(2026, 1, 1, tzinfo=UTC)),
        Project("prj-other", "PocketSky", (), None, None, datetime(2026, 1, 1, tzinfo=UTC)),
    ),
    connections=(Connection("conn-play", "google_play", "account", None, "Google Play", "active", None),),
    bindings=(
        Binding("prj-weather", "conn-play", "google_play", "store_app", MAGIC_WEATHER, "manual"),
        Binding("prj-other", "conn-play", "google_play", "store_app", POCKET_SKY, "manual"),
    ),
)


class Clock:
    def __init__(self) -> None:
        self.now = NOW

    def __call__(self) -> datetime:
        self.now += timedelta(hours=1)
        return self.now


def setup(
    developer: FakeDeveloper | None = None, **fake: object
) -> tuple[GooglePlayConnector, FakeGooglePlayApi, Any]:
    key = docs_key()
    api = FakeGooglePlayApi(developer=developer or docs_sample(), public_key=key.public_key(), **fake)  # type: ignore[arg-type]
    connector = GooglePlayConnector(docs_credential(key), transport=api, now=lambda: NOW)
    return connector, api, make_client(connector.egress_domains, api)


def build(data_dir: Path) -> duckdb.DuckDBPyConnection:
    target = data_dir / "mia.duckdb"
    rebuild_warehouse(
        data_dir / "lake", target, load_models(models_dir()), load_catalog(catalog_dir()), SNAPSHOT
    )
    return duckdb.connect(str(target), read_only=True)


# --- declaration -------------------------------------------------------------------------------------------


def test_streams_are_declared_by_the_connector() -> None:
    spec = GooglePlayConnector().spec
    for name, schema in (("base_plan_prices", BASE_PLAN_PRICES_SCHEMA), ("releases", RELEASES_SCHEMA)):
        stream = spec.stream(name)
        assert stream.cursor is Cursor.FULL_SNAPSHOT
        assert stream.replacement.mode is ReplacementMode.APPEND
        assert RAW_SCHEMAS[name] == schema
        assert f"google_play__{name}" not in PENDING_RAW_SCHEMAS
        assert declared_raw_schemas()[f"google_play__{name}"] == schema
    assert "never derives a price from a discount" in spec.stream("base_plan_prices").caveats
    assert "deletes it without committing" in spec.stream("releases").caveats
    assert RELEASES_SCHEMA.names == [
        "package_name", "track", "version_name", "version_code", "release_status", "user_fraction",
        "repo_commit",
    ]  # fmt: skip
    assert "track releases are read inside a draft edit" in str(spec.auth.notice)


# --- prices ------------------------------------------------------------------------------------------------


async def test_prices_read_base_plans_offer_phases_and_one_time_products(tmp_path: Path) -> None:
    connector, api, client = setup()
    writer = LakeWriter(tmp_path / "lake", clock=Clock())
    record = await connector.pull_base_plan_prices_to_lake(client, writer)
    assert (record.status, record.rows, record.account_id) == ("written", 9, DOCS_ACCOUNT)
    rows = await connector.base_plan_prices(client, connector._tokens_for(None), MAGIC_WEATHER)
    got = sorted(
        (
        (r["product_kind"], r["product_id"], r["base_plan_id"], r["purchase_option_id"], r["offer_id"],
         r["offer_phase"], r["phase_duration"], r["phase_recurrence_count"], r["phase_pricing"],
         r["region_code"], r["price"], r["absolute_discount"], r["relative_discount"], r["currency"],
         r["state"])
        for r in rows
        ),
        key=str,
    )  # fmt: skip
    n = None
    assert got == sorted([
        ("one_time", "remove_ads", n, "legacy-base", n, n, n, n, n, "DE", Decimal("2.99"), n, n, "EUR",
         "ACTIVE"),
        ("one_time", "remove_ads", n, "legacy-base", n, n, n, n, n, "US", Decimal("2.99"), n, n, "USD",
         "ACTIVE"),
        ("subscription", "premium", "annual", n, n, n, n, n, n, "US", Decimal("39.99"), n, n, "USD",
         "INACTIVE"),
        ("subscription", "premium", "monthly", n, n, n, n, n, n, "TR", Decimal("149.99"), n, n, "TRY",
         "ACTIVE"),
        ("subscription", "premium", "monthly", n, n, n, n, n, n, "US", Decimal("4.99"), n, n, "USD",
         "ACTIVE"),
        ("subscription", "premium", "monthly", n, "free-week", 0, "P1W", 1, "free", "US", n, n, n, n,
         "ACTIVE"),
        ("subscription", "premium", "monthly", n, "free-week", 1, "P1M", 1, "absolute_discount", "US", n,
         Decimal("1"), n, "USD", "ACTIVE"),
        ("subscription", "premium", "monthly", n, "intro-half", 0, "P1M", 3, "price", "US",
         Decimal("2.49"), n, n, "USD", "ACTIVE"),
        ("subscription", "premium", "monthly", n, "intro-half", 0, "P1M", 3, "relative_discount", "TR", n,
         n, Decimal("0.5"), n, "ACTIVE"),
    ], key=str)  # fmt: skip
    # PocketSky has no products, but its listings are read too
    paths = {u.split("?", 1)[0].split("/applications/", 1)[1] for u in api.seen if "/applications/" in u}
    assert f"{MAGIC_WEATHER}/subscriptions/-/basePlans/-/offers" in paths
    assert f"{POCKET_SKY}/oneTimeProducts" in paths
    # the same snapshot again writes nothing (V-08)
    again = await connector.pull_base_plan_prices_to_lake(client, writer)
    assert again.status == "unchanged"


async def test_prices_without_the_monetization_permission_write_nothing(tmp_path: Path) -> None:
    connector, _, client = setup(forbidden=frozenset({"monetization"}))
    writer = LakeWriter(tmp_path / "lake", clock=Clock())
    with pytest.raises(PermissionMissing) as caught:
        await connector.pull_base_plan_prices_to_lake(client, writer)
    assert caught.value.permission == PERMISSION_MONETIZATION
    assert caught.value.optional  # optional at the connection test, so optional at pull time (P11.40)
    assert "View app information" in PERMISSION_MONETIZATION
    assert not list((tmp_path / "lake").rglob("*.parquet"))


def test_money_is_exact_and_an_offer_phase_states_exactly_one_pricing() -> None:
    assert money(fake_money("JPY", "480"), "x") == (Decimal("480"), "JPY")
    assert money({"currencyCode": "USD", "units": "4", "nanos": 990000000}, "x") == (Decimal("4.99"), "USD")
    with pytest.raises(BadResponse, match="ISO 4217"):
        money({"currencyCode": "usd", "units": "4"}, "x")
    with pytest.raises(BadResponse, match="does not fit"):
        money({"currencyCode": "USD", "units": "4", "nanos": -1}, "x")
    offer = {
        "productId": "p", "basePlanId": "b", "offerId": "o",
        "phases": [{"regionalConfigs": [{"regionCode": "US", "free": {}, "relativeDiscount": 0.1}]}],
    }  # fmt: skip
    with pytest.raises(BadResponse, match="exactly one of"):
        offer_rows(offer, MAGIC_WEATHER)
    offer["phases"] = [{"regionalConfigs": [{"regionCode": "US", "relativeDiscount": 1.5}]}]
    with pytest.raises(BadResponse, match="fraction"):
        offer_rows(offer, MAGIC_WEATHER)


# --- releases ----------------------------------------------------------------------------------------------


async def test_releases_are_read_inside_an_edit_that_is_deleted_and_name_no_commit(tmp_path: Path) -> None:
    connector, api, client = setup()
    writer = LakeWriter(tmp_path / "lake", clock=Clock())
    record = await connector.pull_releases_to_lake(client, writer)
    assert (record.status, record.rows) == ("written", 5)
    assert api.edits_opened == 2  # one edit per app
    assert api.open_edits == {}  # every one deleted
    assert not any(":commit" in u for u in api.seen)
    rows = await connector.releases(client, connector._tokens_for(None), MAGIC_WEATHER)
    assert [
        (r["track"], r["version_name"], r["version_code"], r["release_status"], r["user_fraction"])
        for r in rows
    ] == [
        ("production", "3.2.1", "321", "inProgress", Decimal("0.2")),
        ("production", "3.2.0", "320", "completed", None),
        ("internal", "3.3.0 (330)", "330", "completed", None),
        ("internal", "3.3.0 (330)", "331", "completed", None),
    ]  # the beta draft has no version code and is not listed
    assert {r["repo_commit"] for r in rows} == {None}  # Play names no commit (V-07)
    assert api.open_edits == {}


async def test_a_failed_track_read_still_deletes_the_edit() -> None:
    developer = docs_sample()
    developer.tracks[MAGIC_WEATHER] = [{"track": "production", "releases": [{"versionCodes": ["3.2"]}]}]
    connector, api, client = setup(developer)
    with pytest.raises(BadResponse, match="not an integer"):
        await connector.releases(client, connector._tokens_for(None), MAGIC_WEATHER)
    assert api.edits_opened == 1
    assert api.open_edits == {}


async def test_releases_without_permission_to_open_an_edit_name_it() -> None:
    connector, _, client = setup(forbidden=frozenset({"edits"}))
    with pytest.raises(PermissionMissing) as caught:
        await connector.releases(client, connector._tokens_for(None), MAGIC_WEATHER)
    assert caught.value.permission == PERMISSION_RELEASES
    assert caught.value.optional


def test_a_release_names_its_commit_never() -> None:
    body = {
        "tracks": [{"track": "production", "releases": [{"name": "v2.0.0 (abc1234)", "versionCodes": [7]}]}]
    }
    [row] = release_rows(body, MAGIC_WEATHER)
    assert (row["version_code"], row["repo_commit"]) == ("7", None)  # never parsed from the name (V-07)


# --- connection test ---------------------------------------------------------------------------------------


async def test_connection_test_reports_whether_prices_are_readable() -> None:
    connector, _, _ = setup()
    assert connector._credential is not None
    message = (await connector.test_connection(dict(connector._credential))).message
    assert message.endswith("Subscription and product prices are readable.")
    narrow, _, _ = setup(forbidden=frozenset({"monetization"}))
    assert narrow._credential is not None
    message = (await narrow.test_connection(dict(narrow._credential))).message
    assert message.endswith(
        f"Subscription and product prices are not readable (optional; needs the {PERMISSION_MONETIZATION})."
    )


async def test_empty_monetization_listing_204_is_empty_while_200_empty_fails() -> None:
    developer = docs_sample()
    developer.subscriptions[MAGIC_WEATHER] = []
    connector, api, _ = setup(developer)
    assert connector._credential is not None
    message = (await connector.test_connection(dict(connector._credential))).message
    assert message.endswith("Subscription and product prices are readable.")

    async def empty_200(request: Request) -> Response:
        if request.url.startswith("https://androidpublisher.googleapis.com/"):
            return Response(200, b"", {"Content-Type": "application/json"})
        return await api(request)

    bad_client = make_client(connector.egress_domains, empty_200)
    with pytest.raises(BadResponse, match="the answer is not a JSON object"):
        await connector._get(
            bad_client,
            connector._tokens_for(None),
            "https://androidpublisher.googleapis.com/androidpublisher/v3/applications/com.example.app/subscriptions",
            None,
            PERMISSION_MONETIZATION,
        )


# --- empty to filled ---------------------------------------------------------------------------------------


async def test_hist_tables_carry_play_rows_and_version_a_price_change(tmp_path: Path) -> None:
    with build(tmp_path) as conn:
        assert conn.execute("SELECT count(*) FROM hist.product_prices").fetchone() == (0,)
        assert conn.execute("SELECT count(*) FROM hist.app_builds").fetchone() == (0,)

    developer = docs_sample()
    connector, _, client = setup(developer)
    writer = LakeWriter(tmp_path / "lake", clock=Clock())
    first_prices = await connector.pull_base_plan_prices_to_lake(client, writer)
    first_releases = await connector.pull_releases_to_lake(client, writer)
    with build(tmp_path) as conn:
        assert conn.execute("SELECT count(*) FROM hist.product_prices").fetchone() == (9,)
        assert conn.execute(
            "SELECT source, product_kind, base_plan_id, offer_id, offer_phase, phase_pricing, country, "
            "CAST(price AS VARCHAR), CAST(relative_discount AS VARCHAR), currency, project_id, pull_id "
            "FROM hist.product_prices WHERE offer_id = 'intro-half' ORDER BY country"
        ).fetchall() == [
            ("google_play", "subscription", "monthly", "intro-half", 0, "relative_discount", "TR", None,
             "0.500000000", None, "prj-weather", first_prices.pull_id),
            ("google_play", "subscription", "monthly", "intro-half", 0, "price", "US", "2.490000000", None,
             "USD", "prj-weather", first_prices.pull_id),
        ]  # fmt: skip
        assert conn.execute(
            "SELECT store_app_ref, track, version, build, release_state, CAST(user_fraction AS VARCHAR), "
            "repo_commit, project_id, pull_id FROM hist.app_builds ORDER BY store_app_ref, track, build"
        ).fetchall() == [
            (MAGIC_WEATHER, "internal", "3.3.0 (330)", "330", "completed", None, None, "prj-weather",
             first_releases.pull_id),
            (MAGIC_WEATHER, "internal", "3.3.0 (330)", "331", "completed", None, None, "prj-weather",
             first_releases.pull_id),
            (MAGIC_WEATHER, "production", "3.2.0", "320", "completed", None, None, "prj-weather",
             first_releases.pull_id),
            (MAGIC_WEATHER, "production", "3.2.1", "321", "inProgress", "0.200000000", None, "prj-weather",
             first_releases.pull_id),
            (POCKET_SKY, "production", "1.0", "1", "completed", None, None, "prj-other",
             first_releases.pull_id),
        ]  # fmt: skip

    # the US monthly price changes; the next snapshot closes the old version
    plan = developer.subscriptions[MAGIC_WEATHER][0]["basePlans"][0]
    plan["regionalConfigs"][0]["price"] = fake_money("USD", "5.99")
    second = await connector.pull_base_plan_prices_to_lake(client, writer)
    assert second.status == "written"
    with build(tmp_path) as conn:
        versions = conn.execute(
            "SELECT CAST(price AS VARCHAR), valid_from, valid_to FROM hist.product_prices "
            "WHERE base_plan_id = 'monthly' AND offer_id IS NULL AND country = 'US' ORDER BY valid_from"
        ).fetchall()
        assert [v[0] for v in versions] == ["4.990000000", "5.990000000"]
        assert versions[0][2] == versions[1][1] == second.pulled_at
        assert versions[0][1] == first_prices.pulled_at
        assert conn.execute(
            "SELECT count(*) FROM hist.product_prices WHERE valid_to = 'infinity'::TIMESTAMPTZ"
        ).fetchone() == (9,)
