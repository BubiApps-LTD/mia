# SPDX-License-Identifier: AGPL-3.0-only

"""Acceptance test for P15.23: every core and hist country column is ISO 3166-1 alpha-2.

- ``link.country_codes`` is a static model: every officially assigned ISO 3166-1 code (alpha-2 and alpha-3)
  plus Apple's XKS storefront for Kosovo mapped to the user-assigned XK.
- ``hist.product_prices.country`` is alpha-2 for App Store rows (Apple's alpha-3 territory looked up in the
  table) and Play rows alike; ``country_reported`` keeps the store's own code.
- ``core.store_reviews`` and ``hist.store_reviews_versions`` keep ``territory`` as Apple reports it and gain
  ``country`` (alpha-2; NULL for Google Play and for a territory the table does not list, never guessed).
- ``core.store_engagement_daily`` and ``hist.store_engagement_daily_versions`` keep Apple's Analytics Reports
  ``Territory`` as reported in ``territory`` and carry ``country`` as alpha-2: a two-letter Territory that the
  table lists stays as is, a three-letter one (should Apple write ISO alpha-3 there, unconfirmed on live
  files) is looked up like the API territories, an unlisted code is NULL.
- A scan of every ``country`` column of the built core and hist tables finds no value that is not two
  letters (GA4's country names in the firebase events tables are documented as names and left out).
- The country lookup of the engagement table builds on a report history as large as a real account's
  (hundreds of instances that replace each other's days): an ``IN`` join over both code columns made DuckDB
  2.0.0 fail there with an internal error, and with it every publish of the pilot (2026-12-17).
"""

from datetime import UTC, datetime, timedelta
from pathlib import Path

import duckdb
import pytest

from mia.connectors.app_store_connect import AppStoreConnectConnector
from mia.connectors.app_store_connect import fake as asc_fake
from mia.connectors.base import make_client
from mia.connectors.google_play import GooglePlayConnector
from mia.connectors.google_play import fake as play_fake
from mia.lake.writer import LakeWriter
from mia.state.projects import Binding, Connection, Project, ProjectSnapshot
from mia.warehouse.catalog import catalog_dir, load_catalog
from mia.warehouse.graph import load_models, models_dir
from mia.warehouse.raw import rebuild_warehouse

NOW = datetime(2026, 1, 10, 18, 0, tzinfo=UTC)
ASC_APP = "1584931234"
GA4_NAME_TABLES = frozenset({"core.firebase_events", "hist.firebase_events_versions"})
SNAPSHOT = ProjectSnapshot(
    projects=(Project("prj-weather", "MagicWeather", (), None, None, datetime(2026, 1, 1, tzinfo=UTC)),),
    connections=(
        Connection("conn-asc", "app_store_connect", "account", None, "App Store Connect", "active", None),
        Connection("conn-play", "google_play", "account", None, "Google Play", "active", None),
    ),
    bindings=(
        Binding("prj-weather", "conn-asc", "app_store_connect", "store_app", ASC_APP, "manual"),
        Binding("prj-weather", "conn-play", "google_play", "store_app", play_fake.MAGIC_WEATHER, "manual"),
    ),
)


class Clock:
    def __init__(self) -> None:
        self.now = NOW

    def __call__(self) -> datetime:
        self.now += timedelta(hours=1)
        return self.now


def _review(number: int, territory: str) -> dict[str, object]:
    return {
        "id": f"00000046-1d5b-6f03-a3d1-6c1e0000010{number}",
        "rating": 4,
        "title": "Synthetic",
        "body": "Synthetic review.",
        "nickname": f"tester{number}",
        "territory": territory,
        "created": f"2026-01-09T0{number}:00:00-08:00",
    }


async def _pull_all(lake: Path) -> None:
    writer = LakeWriter(lake, clock=Clock())
    team = asc_fake.docs_sample()
    # newest first: a Kosovo storefront (Apple's XKS) and a code ISO does not list, then the docs reviews
    team.reviews[ASC_APP] = [_review(2, "XKS"), _review(1, "ZZZ"), *team.reviews[ASC_APP]]
    # engagement: the docs instances write US and DE; one more day with three-letter and unlisted territories
    team.analytics_instances["rep-eng-on"] = [
        *team.analytics_instances["rep-eng-on"],
        {"id": "inst-eng-0108", "granularity": "DAILY", "processingDate": "2026-01-08", "segments": [
            asc_fake.tsv(asc_fake.ENGAGEMENT_COLUMNS, [
                asc_fake.engagement_line("2026-01-07", "GBR", "Impression", "30", "25"),
                asc_fake.engagement_line("2026-01-07", "XKS", "Impression", "12", "10"),
                asc_fake.engagement_line("2026-01-07", "ZZZ", "Impression", "8", "8")])]},
    ]  # fmt: skip
    key = asc_fake.docs_key()
    api = asc_fake.FakeAppStoreConnectApi(team=team, public_key=key.public_key())
    asc = AppStoreConnectConnector(asc_fake.docs_credential(key), transport=api, now=lambda: NOW)
    asc_client = make_client(asc.egress_domains, api)
    await asc.pull_price_schedules_to_lake(asc_client, writer)
    await asc.pull_reviews_to_lake(asc_client, writer, ASC_APP)
    await asc.pull_analytics_to_lake(asc_client, writer, ASC_APP)

    play_key = play_fake.docs_key()
    play_api = play_fake.FakeGooglePlayApi(
        developer=play_fake.docs_sample(), public_key=play_key.public_key()
    )
    play = GooglePlayConnector(play_fake.docs_credential(play_key), transport=play_api, now=lambda: NOW)
    await play.pull_base_plan_prices_to_lake(make_client(play.egress_domains, play_api), writer)


def _build(data_dir: Path) -> duckdb.DuckDBPyConnection:
    target = data_dir / "mia.duckdb"
    rebuild_warehouse(
        data_dir / "lake", target, load_models(models_dir()), load_catalog(catalog_dir()), SNAPSHOT
    )
    return duckdb.connect(str(target), read_only=True)


async def test_core_and_hist_country_columns_are_alpha2(tmp_path: Path) -> None:
    await _pull_all(tmp_path / "lake")
    with _build(tmp_path) as conn:
        # the code table: 249 officially assigned codes plus Kosovo, one row per alpha-3 code
        assert conn.execute(
            "SELECT count(*), count(DISTINCT alpha3), count(DISTINCT alpha2) FROM link.country_codes"
        ).fetchone() == (250, 250, 250)
        assert conn.execute(
            "SELECT alpha3, alpha2, assignment FROM link.country_codes"
            " WHERE alpha3 IN ('USA', 'DEU', 'TUR', 'XKS', 'GBR') ORDER BY alpha3"
        ).fetchall() == [
            ("DEU", "DE", "official"), ("GBR", "GB", "official"), ("TUR", "TR", "official"),
            ("USA", "US", "official"), ("XKS", "XK", "user_assigned"),
        ]  # fmt: skip

        # hist.product_prices: App Store territories as alpha-2 with Apple's code kept; Play as is
        assert conn.execute(
            "SELECT DISTINCT source, country, country_reported FROM hist.product_prices ORDER BY ALL"
        ).fetchall() == [
            ("app_store_connect", "DE", "DEU"), ("app_store_connect", "TR", "TUR"),
            ("app_store_connect", "US", "USA"),
            ("google_play", "DE", "DE"), ("google_play", "TR", "TR"), ("google_play", "US", "US"),
        ]  # fmt: skip

        # reviews: territory as reported, country alpha-2; an unlisted code is NULL, never guessed
        expected = [
            ("DEU", "DE"), ("TUR", "TR"), ("USA", "US"), ("XKS", "XK"), ("ZZZ", None),
        ]  # fmt: skip
        for table in ("core.store_reviews", "hist.store_reviews_versions"):
            assert (
                conn.execute(
                    f"SELECT DISTINCT territory, country FROM {table} ORDER BY territory"  # noqa: S608 - fixed names
                ).fetchall()
                == expected
            ), table

        # engagement: Territory as reported, country alpha-2 (two letters kept, three letters looked up)
        expected = [
            ("DE", "DE"), ("GBR", "GB"), ("US", "US"), ("XKS", "XK"), ("ZZZ", None),
        ]  # fmt: skip
        for table in ("core.store_engagement_daily", "hist.store_engagement_daily_versions"):
            assert (
                conn.execute(
                    f"SELECT DISTINCT territory, country FROM {table} ORDER BY territory"  # noqa: S608 - fixed names
                ).fetchall()
                == expected
            ), table

        # every country column of the built core and hist tables holds two-letter codes only
        columns = conn.execute(
            "SELECT schema_name || '.' || table_name FROM duckdb_columns()"
            " WHERE schema_name IN ('core', 'hist') AND column_name = 'country' ORDER BY 1"
        ).fetchall()
        relations = [r for (r,) in columns if r not in GA4_NAME_TABLES]
        assert "hist.product_prices" in relations
        assert "core.store_reviews" in relations
        assert "hist.store_reviews_versions" in relations
        assert "core.store_engagement_daily" in relations
        assert "hist.store_engagement_daily_versions" in relations
        for relation in relations:
            bad = conn.execute(
                f"SELECT count(*) FROM {relation} WHERE length(country) <> 2"  # noqa: S608 - catalog names
            ).fetchone()
            assert bad == (0,), relation


def _engagement_history(conn: duckdb.DuckDBPyConnection, rows: int) -> None:
    """The inputs of ``core.store_engagement_daily`` for 4 apps x 330 instances that overlap on 50 days."""
    conn.execute("CREATE SCHEMA raw; CREATE SCHEMA core; CREATE SCHEMA link")
    codes = load_models(models_dir()).models["link.country_codes"].sql
    conn.execute(f"CREATE TABLE link.country_codes AS {codes}")
    conn.execute(
        "CREATE TABLE core.project_bindings AS SELECT 'app_store_connect' AS source, 'store_app' AS"
        " selector_type, '100' AS selector_value, 'prj-a' AS project_id"
    )
    conn.execute(
        """CREATE TABLE raw.published_pulls AS
        SELECT 'app_store_connect' AS source, 'analytics_engagement_daily' AS stream, 'acc' AS account_id,
            'pull-' || a || '-' || v AS pull_id, pull_id AS data_pull_id,
            TIMESTAMPTZ '2026-01-01 00:00:00Z' + to_hours(v) AS pulled_at,
            CAST(DATE '2026-01-01' + CAST(v AS INTEGER) AS VARCHAR) AS source_revision
        FROM range(4) AS x(a), range(330) AS y(v)"""
    )
    conn.execute(
        """CREATE TABLE raw.app_store_connect__analytics_engagement_daily AS
        WITH dice AS (  -- fixed pseudo-random numbers in [0, 1): the same rows on every run
            SELECT i, hash(i, 1) / 2.0 ** 64 AS d1, hash(i, 2) / 2.0 ** 64 AS d2,
                hash(i, 3) / 2.0 ** 64 AS d3,
                CAST(hash(i, 4) % 4 AS INTEGER) AS a, CAST(hash(i, 5) % 330 AS INTEGER) AS v
            FROM range($1) AS t(i)
        ),
        codes AS (SELECT list(alpha2 ORDER BY alpha3) AS l FROM link.country_codes)
        SELECT 'acc' AS account_id, 'pull-' || a || '-' || v AS pull_id, CAST(100 + a AS VARCHAR) AS app_id,
            DATE '2025-01-01' + CAST(v + floor(d1 * 3) AS INTEGER) % 50 AS source_date,
            'America/Los_Angeles' AS source_tz, i AS line_number, DATE '2026-01-01' + v AS processing_date,
            'note' AS privacy_note,
            CAST(json_object(
                'Event', 'Impression', 'Device', 'iPhone', 'Platform Version', 'iOS ' || floor(d3 * 40),
                'Territory', (SELECT l FROM codes)[1 + CAST(floor(d2 ** 3 * 170) AS INTEGER)],
                'Counts', CAST(CAST(floor(d1 * 300) AS INTEGER) AS VARCHAR), 'Unique Counts', ''
            ) AS VARCHAR) AS fields_json
        FROM dice ORDER BY a, v, i""",
        [rows],
    )


@pytest.mark.parametrize("threads", [1, 2])
def test_engagement_country_lookup_builds_on_a_large_report_history(threads: int) -> None:
    model = load_models(models_dir()).models["core.store_engagement_daily"]
    with duckdb.connect(config={"threads": threads}) as conn:
        _engagement_history(conn, 310_000)
        conn.execute(f"CREATE TABLE built AS {model.sql}")
        rows, uncoded, changed = conn.execute(
            "SELECT count(*), count(*) FILTER (country IS NULL), count(*) FILTER (country <> territory)"
            " FROM built"
        ).fetchone() or (0, 0, 0)
        assert rows > 0
        assert (uncoded, changed) == (0, 0)  # every territory here is a listed two-letter code
