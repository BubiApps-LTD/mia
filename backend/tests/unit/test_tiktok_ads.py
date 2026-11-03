# SPDX-License-Identifier: AGPL-3.0-only

"""C-11 TikTok Ads (P6.04): declaration with the company-only notice (R-03), advertiser authorization →
permanent access token, the integrated report in 30-day windows (synchronous pages, or an asynchronous report
task for a large report), TikTok's codes (40100 rate limit, 401xx token, 40001 permission), campaign and ad
group snapshots, ``core`` rows with project bindings, ``live_get``, card.

The committed fixture (``tests/fixtures/connectors/tiktok_ads``, ``fixture_origin: docs``) is what the
recorder writes from the fake API's documented sample (campaign-country days of 2026-01-05..07); it is
regenerated with ``MIA_REGENERATE_FIXTURES=1``. The golden file holds the raw rows it must produce.
"""

import json
import os
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import duckdb
import pytest

from mia.connectors.base import (
    AuthError,
    Category,
    ConnectionLevel,
    EntityNotFoundError,
    HttpClient,
    NotPublished,
    PermissionMissing,
    RateLimited,
    RequestRejected,
    TransientError,
    make_client,
)
from mia.connectors.base.card import CardConnector, UserOAuthConnector
from mia.connectors.base.recorder import ReplayTransport, fixture_leaks, load_fixture, record
from mia.connectors.base.spec import AuthType, Cursor, ReplacementMode
from mia.connectors.registry import connector_by_id
from mia.connectors.tiktok_ads import API_VERSION, STREAMS, TikTokAdsConnector
from mia.connectors.tiktok_ads.connector import (
    MINUTE_LIMIT_WAIT,
    SYNC_PAGE_LIMIT,
    TikTokError,
    classify,
    rate_limit_wait,
)
from mia.connectors.tiktok_ads.entities import ADGROUPS, APPS, CAMPAIGNS
from mia.connectors.tiktok_ads.fake import (
    AD_IOS,
    ADGROUP_ANDROID,
    ADGROUP_IOS,
    ANDROID_APP,
    CAMPAIGN_ANDROID,
    CAMPAIGN_IOS,
    CAMPAIGN_WEB,
    DOCS_ADVERTISER,
    DOCS_APP_ID,
    DOCS_SECRET,
    GOOD_AUTH_CODE,
    IOS_APP,
    FakeAdvertiser,
    FakeTikTokApi,
    docs_credential,
    docs_sample,
)
from mia.connectors.tiktok_ads.reports import (
    AD_COUNTRY_DAILY,
    ADGROUP_COUNTRY_DAILY,
    CAMPAIGN_COUNTRY_DAILY,
)
from mia.lake.writer import LakeWriter
from mia.state.projects import Binding, Connection, Project, ProjectSnapshot
from mia.warehouse.catalog import catalog_dir, load_catalog
from mia.warehouse.graph import load_models, models_dir
from mia.warehouse.raw import declared_raw_schemas
from tests._versions_oracle import rebuild_checked as rebuild_warehouse

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
TT_FIXTURE = FIXTURES / "connectors" / "tiktok_ads" / "2026-01-05_2026-01-07.json"
TT_GOLDEN = FIXTURES / "golden" / "tiktok_ads" / "raw_campaign_country_daily.json"
WINDOW = (date(2026, 1, 5), date(2026, 1, 7))
FIXED_SALT = b"tiktok-ads-docs-fixture"
NOW = datetime(2026, 1, 10, 18, 0, tzinfo=UTC)
CREATED = datetime(2026, 1, 1, tzinfo=UTC)
SNAPSHOT = ProjectSnapshot(
    projects=(
        Project("prj-weather", "MagicWeather", (), None, None, CREATED),
        Project("prj-other", "Other", (), None, None, CREATED),
    ),
    connections=(Connection("conn-tt", "tiktok_ads", "account", None, "TikTok Ads", "active", None),),
    bindings=(
        Binding("prj-weather", "conn-tt", "tiktok_ads", "campaign", CAMPAIGN_IOS, "auto"),
        Binding("prj-other", "conn-tt", "tiktok_ads", "campaign", CAMPAIGN_ANDROID, "manual"),
    ),
)


class Sleeps:
    def __init__(self) -> None:
        self.seconds: list[float] = []

    async def __call__(self, seconds: float) -> None:
        self.seconds.append(seconds)


class Clock:
    def __init__(self) -> None:
        self.now = NOW

    def __call__(self) -> datetime:
        self.now += timedelta(minutes=1)
        return self.now


def setup(**fake: Any) -> tuple[TikTokAdsConnector, FakeTikTokApi, HttpClient, Sleeps]:
    api = FakeTikTokApi(advertisers=[fake.pop("advertiser", None) or docs_sample()], **fake)
    sleeps = Sleeps()
    connector = TikTokAdsConnector(docs_credential(), transport=api, now=lambda: NOW, sleep=sleeps)

    async def no_wait(_: float) -> None:
        return None

    return connector, api, make_client(connector.egress_domains, api, sleep=no_wait), sleeps


def query(url: str) -> dict[str, str]:
    return {k: v[0] for k, v in parse_qs(urlsplit(url).query).items()}


def build(data_dir: Path) -> duckdb.DuckDBPyConnection:
    target = data_dir / "mia.duckdb"
    rebuild_warehouse(
        data_dir / "lake", target, load_models(models_dir()), load_catalog(catalog_dir()), SNAPSHOT
    )
    return duckdb.connect(str(target), read_only=True)


# --- declaration -------------------------------------------------------------------------------------------


def test_declaration_is_an_account_level_advertiser_oauth_ads_source_with_the_company_notice() -> None:
    connector = connector_by_id("tiktok_ads")
    assert isinstance(connector, TikTokAdsConnector)
    assert isinstance(connector, CardConnector)
    assert isinstance(connector, UserOAuthConnector)
    spec = connector.spec
    assert (spec.category, spec.auth.type, spec.connection_level, spec.api_version) == (
        Category.ADS,
        AuthType.OAUTH2_USER,
        ConnectionLevel.ACCOUNT,
        API_VERSION,
    )
    assert API_VERSION == "v1.3"
    assert spec.egress_domains == frozenset({"business-api.tiktok.com"})
    assert spec.auth.credential_schema["required"] == ["app_id", "secret", "advertiser_id"]
    props = spec.auth.credential_schema["properties"]
    assert props["secret"]["writeOnly"] is True
    assert props["access_token"]["writeOnly"] is True
    notice = spec.auth.notice or ""
    assert "companies only" in notice
    assert "company-domain" in notice
    assert "website" in notice
    assert (spec.rate_limit.requests_per_second, spec.rate_limit.requests_per_hour) == (10, 36000)
    assert [s.name for s in spec.streams] == [*(s.name for s in STREAMS), "campaigns", "adgroups", "apps"]
    for stream in STREAMS:
        declared = spec.stream(stream.name)
        assert declared.cursor is Cursor.DATE_WINDOW
        assert (declared.max_window_days, declared.restatement_days) == (30, 2)
        assert declared.attribution_lookback_days == 28
        assert declared.replacement.mode is ReplacementMode.REPLACE_SCOPE
    for name in ("campaigns", "adgroups", "apps"):
        assert spec.stream(name).replacement.mode is ReplacementMode.KEYED_UPSERT
    assert {f"tiktok_ads__{s}" for s in ("campaign_country_daily", "adgroups", "campaigns", "apps")} <= set(
        declared_raw_schemas()
    )


def test_declared_rules_match_the_demo_streams() -> None:
    from mia.cli import version_rules
    from mia.demo.generator import VERSION_RULES

    for stream in ("campaigns", "campaign_country_daily"):
        ours, demo = version_rules()[("tiktok_ads", stream)], VERSION_RULES[("tiktok_ads", stream)]
        assert (ours.mode, ours.key, ours.scope) == (demo.mode, demo.key, demo.scope)


# --- advertiser authorization ------------------------------------------------------------------------------


def test_authorization_url_is_tiktoks_advertiser_page_for_the_developer_app() -> None:
    url = TikTokAdsConnector().authorization_url(
        docs_credential(), "http://127.0.0.1:8484/oauth/callback", "st-1", "challenge"
    )
    parts = urlsplit(url)
    assert (parts.scheme, parts.netloc, parts.path) == ("https", "business-api.tiktok.com", "/portal/auth")
    assert query(url) == {
        "app_id": DOCS_APP_ID,
        "state": "st-1",
        "redirect_uri": "http://127.0.0.1:8484/oauth/callback",
    }
    assert DOCS_SECRET not in url
    with pytest.raises(AuthError, match="app ID"):
        TikTokAdsConnector().authorization_url({}, "http://127.0.0.1:1/oauth/callback", "s", "c")


async def test_the_auth_code_is_traded_once_for_the_permanent_token() -> None:
    api = FakeTikTokApi(advertisers=[docs_sample()])
    connector = TikTokAdsConnector(transport=api)
    credential = {k: v for k, v in docs_credential().items() if k != "access_token"}
    fields = await connector.complete_authorization(credential, GOOD_AUTH_CODE, "http://x/oauth/callback", "")
    assert fields == {"access_token": api.token}
    exchange = api.seen[-1]
    assert exchange.endswith("/open_api/v1.3/oauth2/access_token/")
    assert DOCS_SECRET not in exchange  # the secret only in the JSON body
    assert api.bodies_seen[-1] == (
        "oauth2/access_token/",
        {"app_id": DOCS_APP_ID, "secret": DOCS_SECRET, "auth_code": GOOD_AUTH_CODE},
    )
    with pytest.raises(AuthError, match="one hour and only once"):  # single-use
        await connector.complete_authorization(credential, GOOD_AUTH_CODE, "http://x/oauth/callback", "")
    with pytest.raises(AuthError, match="secret"):
        await connector.complete_authorization({**credential, "secret": ""}, "c", "http://x", "")


async def test_a_sign_in_that_did_not_authorize_the_advertiser_is_a_missing_permission() -> None:
    api = FakeTikTokApi(advertisers=[FakeAdvertiser(advertiser_id="7099999999999999999")])
    connector = TikTokAdsConnector(transport=api)
    with pytest.raises(PermissionMissing, match=f"advertiser {DOCS_ADVERTISER}"):
        await connector.complete_authorization(docs_credential(), GOOD_AUTH_CODE, "http://x", "")


async def test_without_a_token_the_card_asks_for_the_sign_in() -> None:
    connector, *_ = setup()
    credential = {k: v for k, v in docs_credential().items() if k != "access_token"}
    with pytest.raises(AuthError, match="Sign in with TikTok"):
        await connector.test_connection(credential)


# --- integrated report -------------------------------------------------------------------------------------


async def test_report_rows_are_advertiser_days_by_country_with_null_for_unreported_values() -> None:
    connector, api, client, _ = setup()
    rows = await connector.read(client, CAMPAIGN_COUNTRY_DAILY, *WINDOW)
    params = query(api.seen[-1])
    assert params["report_type"] == "AUDIENCE"
    assert params["data_level"] == "AUCTION_CAMPAIGN"
    assert json.loads(params["dimensions"]) == ["campaign_id", "stat_time_day", "country_code"]
    assert (params["start_date"], params["end_date"], params["page_size"]) == (
        "2026-01-05",
        "2026-01-07",
        "1000",
    )
    assert api.headers_seen[-1]["Access-Token"] == api.token
    assert [
        (r["source_date"].isoformat(), r["campaign_id"], r["country"], r["country_reported"], str(r["spend"]),
         r["installs_reported"])
        for r in rows
    ] == [
        ("2026-01-05", CAMPAIGN_IOS, "TR", "TR", "3.400000000", 5),
        ("2026-01-05", CAMPAIGN_IOS, "US", "US", "20.100000000", 9),
        ("2026-01-05", CAMPAIGN_ANDROID, "US", "US", "15.000000000", 4),
        ("2026-01-06", CAMPAIGN_IOS, None, "None", "0.250000000", 0),
        ("2026-01-06", CAMPAIGN_IOS, "US", "US", "19.950000000", 8),
        ("2026-01-06", CAMPAIGN_ANDROID, "US", "US", "16.200000000", None),
        ("2026-01-07", CAMPAIGN_IOS, "TR", "TR", "3.100000000", 6),
        ("2026-01-07", CAMPAIGN_WEB, "US", "US", "4.000000000", None),
    ]  # fmt: skip
    assert {(r["source_tz"], r["currency"]) for r in rows} == {("America/Los_Angeles", "USD")}


async def test_ad_group_and_ad_rows_carry_their_parents() -> None:
    connector, _api, client, _ = setup()
    groups = await connector.read(client, ADGROUP_COUNTRY_DAILY, *WINDOW)
    ads = await connector.read(client, AD_COUNTRY_DAILY, *WINDOW)
    assert (groups[0]["adgroup_id"], groups[0]["campaign_id"]) == (ADGROUP_IOS, CAMPAIGN_IOS)
    assert (ads[0]["ad_id"], ads[0]["adgroup_id"], ads[0]["campaign_id"]) == (
        AD_IOS,
        ADGROUP_IOS,
        CAMPAIGN_IOS,
    )
    assert sum(r["spend"] for r in ads) == sum(r["spend"] for r in groups)  # same report, finer level


async def test_windows_are_at_most_30_days_and_every_page_is_read(tmp_path: Path) -> None:
    connector, api, client, _ = setup(page_size=2)
    writer = LakeWriter(tmp_path / "lake", clock=Clock())
    records = await connector.pull_window_to_lake(
        client, writer, CAMPAIGN_COUNTRY_DAILY, date(2025, 11, 1), date(2026, 1, 7)
    )
    windows = sorted({w for w in map(api.window_of, api.seen) if w})
    assert windows == [
        ("2025-11-01", "2025-11-30"),
        ("2025-12-01", "2025-12-30"),
        ("2025-12-31", "2026-01-07"),
    ]
    assert [r.rows for r in records] == [0, 0, 8]  # empty windows are pulls too (V-02)
    assert [query(u)["page"] for u in api.seen if "integrated" in u][-4:] == ["1", "2", "3", "4"]


def test_backfill_runs_newest_window_first() -> None:
    plan = TikTokAdsConnector().backfill_plan(CAMPAIGN_COUNTRY_DAILY, date(2026, 1, 7))
    assert plan[0] == (date(2025, 12, 9), date(2026, 1, 7))
    assert plan[-1][0] == date(2025, 1, 7)
    assert all((b - a).days < 30 for a, b in plan)


def many_rows() -> FakeAdvertiser:
    """The documented rows in three more countries each: 24 report rows, over 20 pages of one row."""
    return FakeAdvertiser(
        rows=[
            {**r, "country_code": chr(65 + i) + chr(65 + j)}
            for i, r in enumerate(docs_sample().rows)
            for j in range(3)
        ]
    )


async def test_a_large_report_runs_as_an_asynchronous_task_with_the_same_rows() -> None:
    connector, api, client, sleeps = setup(advertiser=many_rows(), page_size=1, task_polls=2)
    rows = await connector.read(client, CAMPAIGN_COUNTRY_DAILY, *WINDOW)
    assert len(rows) > SYNC_PAGE_LIMIT
    paths = [urlsplit(u).path.rsplit("/v1.3/", 1)[1] for u in api.seen if "advertiser/info" not in u]
    assert paths == [
        "report/integrated/get/",
        "report/task/create/",
        "report/task/check/",
        "report/task/check/",
        "report/task/check/",
        "report/task/download/",
    ]
    assert sleeps.seconds == [2.0, 4.0]
    created = api.bodies_seen[-1][1]
    assert (created["start_date"], created["end_date"], created["report_type"]) == (
        "2026-01-05",
        "2026-01-07",
        "AUDIENCE",
    )
    sync, sync_api, sync_client, _s = setup(advertiser=many_rows())
    assert rows == await sync.read(sync_client, CAMPAIGN_COUNTRY_DAILY, *WINDOW)  # same rows, one page
    assert not any("task" in u for u in sync_api.seen)


async def test_a_task_still_running_is_given_back_as_not_published() -> None:
    connector, _api, client, _ = setup(advertiser=many_rows(), page_size=1, task_polls=100)
    connector.poll_timeout = 10
    with pytest.raises(NotPublished) as caught:
        await connector.read(client, CAMPAIGN_COUNTRY_DAILY, *WINDOW)
    assert caught.value.retry_after == timedelta(minutes=15)


# --- errors ------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("code", "kind"),
    [
        (40100, TikTokError.RATE_LIMITED),
        (40001, TikTokError.PERMISSION),
        (40102, TikTokError.AUTH),
        (40105, TikTokError.AUTH),
        (50000, TikTokError.TRANSIENT),
        (40002, TikTokError.REJECTED),
    ],
)
def test_codes_map_to_the_shared_kinds(code: int, kind: TikTokError) -> None:
    assert classify(code) is kind


async def test_40100_pauses_five_minutes_or_until_midnight_utc_at_the_daily_limit() -> None:
    connector, _api, client, _ = setup(rate_limit_message="Too many requests. Please retry in some time.")
    with pytest.raises(RateLimited) as caught:
        await connector.read(client, CAMPAIGN_COUNTRY_DAILY, *WINDOW)
    assert caught.value.retry_after == MINUTE_LIMIT_WAIT
    assert client.bucket._paused_until > 0
    assert rate_limit_wait("The daily request limit (QPD) is exceeded.", NOW) == timedelta(hours=6)


async def test_a_revoked_token_an_unknown_advertiser_and_a_long_window_are_kinds() -> None:
    connector, api, client, _ = setup()
    api.token = "rotated"  # noqa: S105 - a fake token
    with pytest.raises(AuthError, match="40105"):
        await connector.read(client, CAMPAIGN_COUNTRY_DAILY, *WINDOW)
    other = TikTokAdsConnector(
        docs_credential(advertiser_id="7099999999999999999"),
        transport=FakeTikTokApi(advertisers=[docs_sample()]),
    )
    with pytest.raises(PermissionMissing):
        await other.test_connection(docs_credential(advertiser_id="7099999999999999999"))
    connector, _api, client, _ = setup(max_days=2)
    with pytest.raises(RequestRejected, match="40002"):
        await connector.read(client, CAMPAIGN_COUNTRY_DAILY, *WINDOW)
    connector, api, client, _ = setup()
    api.status = 503
    with pytest.raises(TransientError):
        await connector.read(client, CAMPAIGN_COUNTRY_DAILY, *WINDOW)


# --- entities, live state, card ----------------------------------------------------------------------------


async def test_campaigns_carry_budget_by_mode_and_the_app_id_of_their_ad_groups() -> None:
    connector, _api, client, _ = setup()
    campaigns = {r["campaign_id"]: r for r in await connector.read_entities(client, CAMPAIGNS)}
    ios, android, web = campaigns[CAMPAIGN_IOS], campaigns[CAMPAIGN_ANDROID], campaigns[CAMPAIGN_WEB]
    assert (ios["daily_budget"], ios["lifetime_budget"], ios["promoted_app_ref"]) == (None, None, IOS_APP)
    assert (android["daily_budget"], android["budget_optimize_on"], android["promoted_app_ref"]) == (
        Decimal("75.5"),
        True,
        ANDROID_APP,
    )
    assert (web["lifetime_budget"], web["promoted_app_ref"]) == (Decimal(500), None)
    assert json.loads(ios["config_json"])["budget_mode"] == "BUDGET_MODE_INFINITE"
    groups = {r["adgroup_id"]: r for r in await connector.read_entities(client, ADGROUPS)}
    assert groups[ADGROUP_ANDROID]["roas_bid"] == Decimal("1.2")
    assert groups[ADGROUP_IOS]["location_ids_json"] == '["298795","6252001"]'


async def test_apps_carry_tiktoks_app_id_and_the_store_keys_tiktok_reports() -> None:
    """P7.01: the app list resolves a campaign's app_id to a store key in link.campaign_app (V-07)."""
    connector, api, client, _ = setup()
    apps = await connector.read_entities(client, APPS)
    assert [(r["tiktok_app_id"], r["platform"], r["package_name"], r["download_url"]) for r in apps] == [
        (IOS_APP, "IOS", None, "https://apps.apple.com/us/app/magicweather/id1500000001"),
        (ANDROID_APP, "ANDROID", "com.example.magicweather",
         "https://play.google.com/store/apps/details?id=com.example.magicweather"),
    ]  # fmt: skip
    assert json.loads(apps[0]["config_json"])["app_name"] == "MagicWeather"
    assert any("/app/list/" in str(url) and "fields" not in str(url) for url in api.seen)


async def test_live_get_reads_a_campaign_an_ad_group_and_an_ad_of_the_advertiser() -> None:
    connector, _api, client, _ = setup()
    campaign = await connector.live_get(f"campaign/{CAMPAIGN_ANDROID}", client)
    assert campaign.fields["budget_optimize_on"] is True
    assert campaign.fields["daily_budget"] == Decimal("75.5")
    group = await connector.live_get(f"adgroup/{ADGROUP_IOS}", client)
    assert (group.fields["conversion_bid_price"], group.fields["location_ids"]) == (
        Decimal("2.35"),
        ["298795", "6252001"],
    )
    ad = await connector.live_get(f"ad/{AD_IOS}", client)
    assert (ad.fields["adgroup_id"], ad.read_at) == (ADGROUP_IOS, NOW)
    with pytest.raises(EntityNotFoundError):
        await connector.live_get("campaign/1999999999999999999", client)
    with pytest.raises(ValueError, match="adgroup"):
        await connector.live_get("adset/1", client)


async def test_connection_test_and_discovery() -> None:
    connector, *_ = setup()
    check = await connector.test_connection(docs_credential())
    assert "MagicWeather TikTok" in check.message
    assert "3 campaign(s)" in check.message
    parts = await connector.discover(docs_credential())
    assert [(p.selector_type, p.selector_value) for p in parts] == [
        ("ad_account", DOCS_ADVERTISER),
        ("campaign", CAMPAIGN_IOS),
        ("campaign", CAMPAIGN_ANDROID),
        ("campaign", CAMPAIGN_WEB),
    ]


# --- core models -------------------------------------------------------------------------------------------


async def test_core_rows_carry_the_bound_project_and_a_newer_pull_replaces_its_days(data_dir: Path) -> None:
    connector, _api, client, _ = setup()
    writer = LakeWriter(data_dir / "lake", clock=Clock())
    await connector.pull_window_to_lake(client, writer, CAMPAIGN_COUNTRY_DAILY, *WINDOW)
    for stream in (CAMPAIGNS, ADGROUPS):
        await connector.pull_snapshot_to_lake(client, writer, stream)
    restated = docs_sample()
    restated.rows = [r for r in restated.rows if not (r["stat_time_day"].startswith("2026-01-06") and
                                                       r["country_code"] == "None")]  # fmt: skip
    later, _a, later_client, _s = setup(advertiser=restated)
    await later.pull_window_to_lake(
        later_client, writer, CAMPAIGN_COUNTRY_DAILY, date(2026, 1, 6), date(2026, 1, 7)
    )
    with build(data_dir) as conn:
        perf = conn.execute(
            "SELECT source_date, campaign_id, country, CAST(spend AS VARCHAR), currency, project_id "
            "FROM core.ad_perf_campaign_country_daily WHERE platform = 'tiktok_ads' "
            "ORDER BY source_date, campaign_id, country NULLS LAST"
        ).fetchall()
        assert len(perf) == 7  # the unknown-country row of 01-06 left with the restatement
        assert (date(2026, 1, 5), CAMPAIGN_ANDROID, "US", "15.000000000", "USD", "prj-other") in perf
        assert (date(2026, 1, 7), CAMPAIGN_WEB, "US", "4.000000000", "USD", None) in perf  # unassigned
        assert conn.execute(
            "SELECT campaign_id, objective, CAST(daily_budget AS VARCHAR), budget_level, promoted_app_ref, "
            "project_id FROM core.ad_campaigns WHERE platform = 'tiktok_ads' ORDER BY campaign_id"
        ).fetchall() == [
            (CAMPAIGN_IOS, "APP_PROMOTION", None, "adset", IOS_APP, "prj-weather"),
            (CAMPAIGN_ANDROID, "APP_PROMOTION", "75.500000000", "campaign", ANDROID_APP, "prj-other"),
            (CAMPAIGN_WEB, "TRAFFIC", None, "campaign", None, None),
        ]
        assert conn.execute(
            "SELECT adset_id, bid_strategy, CAST(daily_budget AS VARCHAR), optimization_goal, "
            "promoted_app_ref, project_id FROM core.ad_sets WHERE platform = 'tiktok_ads' ORDER BY adset_id"
        ).fetchall()[:2] == [
            (ADGROUP_IOS, "BID_TYPE_CUSTOM", "40.000000000", "INSTALL", IOS_APP, "prj-weather"),
            (ADGROUP_ANDROID, "BID_TYPE_NO_BID", None, "VALUE", ANDROID_APP, "prj-other"),
        ]


# --- fixture and golden rows -------------------------------------------------------------------------------


async def test_fixture_is_the_recorders_output_of_the_documented_sample(tmp_path: Path) -> None:
    api = FakeTikTokApi(advertisers=[docs_sample()])
    connector = TikTokAdsConnector(docs_credential())
    out = await record(connector, *WINDOW, tmp_path / "f.json", transport=api, salt=FIXED_SALT)
    document = {**json.loads(out.read_text(encoding="utf-8")), "fixture_origin": "docs"}
    if os.environ.get("MIA_REGENERATE_FIXTURES") == "1":
        TT_FIXTURE.parent.mkdir(parents=True, exist_ok=True)
        TT_FIXTURE.write_text(json.dumps(document, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    committed = load_fixture(TT_FIXTURE)
    assert committed == document
    assert committed["fixture_origin"] == "docs"
    assert fixture_leaks(committed) == []
    assert all(e["request"]["headers"]["Access-Token"] == "[REDACTED]" for e in committed["exchanges"])
    assert all(f"business-api.tiktok.com/open_api/{API_VERSION}/" in e["request"]["url"]
               for e in committed["exchanges"])  # fmt: skip


async def test_fixture_replays_the_golden_rows_twice() -> None:
    replay = ReplayTransport(load_fixture(TT_FIXTURE))
    connector = TikTokAdsConnector(docs_credential())
    client = make_client(connector.egress_domains, replay)
    first = await connector.pull(client, *WINDOW)
    assert len(first) == 8
    assert await connector.pull(client, *WINDOW) == first  # T-02
    rows = await connector.read(client, CAMPAIGN_COUNTRY_DAILY, *WINDOW)
    shown = [
        {
            k: (v.isoformat() if isinstance(v, date) else str(v) if isinstance(v, Decimal) else v)
            for k, v in r.items()
        }
        for r in rows
    ]
    if os.environ.get("MIA_REGENERATE_FIXTURES") == "1":
        TT_GOLDEN.parent.mkdir(parents=True, exist_ok=True)
        TT_GOLDEN.write_text(json.dumps(shown, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    assert shown == json.loads(TT_GOLDEN.read_text(encoding="utf-8"))
