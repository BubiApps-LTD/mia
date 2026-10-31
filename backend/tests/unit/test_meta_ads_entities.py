# SPDX-License-Identifier: AGPL-3.0-only

"""C-09 Meta Ads entities (P4.11): campaign, ad set and ad snapshots with the Advantage+ facts, the
``activities`` change log by ad account days, and ``live_get`` of one campaign, ad set or ad."""

import json
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pyarrow.parquet as pq
import pytest

from mia.connectors.base import BadResponse, EntityNotFoundError, HttpClient, make_client
from mia.connectors.base.spec import Cursor, ReplacementMode
from mia.connectors.meta_ads import MetaAdsConnector
from mia.connectors.meta_ads.entities import (
    ACTIVITIES_STREAM,
    ADS,
    ADSETS,
    CAMPAIGNS,
    ENTITY_STREAMS,
    extra_values,
    meta_time,
    minor_amount,
)
from mia.connectors.meta_ads.fake import (
    AD_IOS,
    ADSET_ANDROID,
    ADSET_IOS,
    ADSET_SKY,
    CAMPAIGN_ANDROID,
    CAMPAIGN_IOS,
    CAMPAIGN_SKY,
    DOCS_ACCOUNT,
    IOS_STORE_URL,
    FakeAccount,
    FakeMetaApi,
    docs_credential,
    docs_sample,
)
from mia.connectors.meta_ads.insights import CAMPAIGN_COUNTRY_DAILY
from mia.connectors.registry import connector_by_id
from mia.lake.writer import LakeWriter

NOW = datetime(2026, 1, 10, 18, 0, tzinfo=UTC)
LA = "America/Los_Angeles"


class Clock:
    def __init__(self) -> None:
        self.now = NOW

    def __call__(self) -> datetime:
        from datetime import timedelta

        self.now += timedelta(minutes=1)
        return self.now


def setup(*extra: FakeAccount) -> tuple[MetaAdsConnector, FakeMetaApi, HttpClient]:
    api = FakeMetaApi(accounts=[docs_sample(), *extra])
    connector = MetaAdsConnector(docs_credential(), transport=api, now=lambda: NOW)

    async def no_wait(_: float) -> None:
        return None

    return connector, api, make_client(connector.egress_domains, api, sleep=no_wait)


# --- declaration -------------------------------------------------------------------------------------------


def test_entity_snapshots_are_daily_keyed_upserts_and_activities_daily_day_scopes() -> None:
    connector = connector_by_id("meta_ads")
    assert isinstance(connector, MetaAdsConnector)
    for stream in ENTITY_STREAMS:
        declared = connector.spec.stream(stream.name)
        assert declared.cursor is Cursor.FULL_SNAPSHOT
        assert (declared.replacement.mode, declared.replacement.scope) == (
            ReplacementMode.KEYED_UPSERT,
            (stream.key,),
        )
        assert declared.schedule.every.days == 1
        assert stream.name in connector.RAW_SCHEMAS
    activities = connector.spec.stream(ACTIVITIES_STREAM)
    assert activities.cursor is Cursor.DATE_WINDOW
    assert (activities.replacement.mode, activities.replacement.scope) == (
        ReplacementMode.REPLACE_SCOPE,
        ("account", "source_date"),
    )
    assert (activities.schedule.every.days, activities.restatement_days) == (1, 1)  # V-06: daily
    assert ACTIVITIES_STREAM in connector.RAW_SCHEMAS


def test_declared_campaign_rule_matches_the_demo_stream() -> None:
    from mia.cli import version_rules
    from mia.demo.generator import VERSION_RULES

    ours, demo = version_rules()[("meta_ads", "campaigns")], VERSION_RULES[("meta_ads", "campaigns")]
    assert (ours.mode, ours.key) == (demo.mode, demo.key)


# --- snapshots ---------------------------------------------------------------------------------------------


async def test_campaigns_carry_budgets_as_amounts_and_the_advantage_plus_facts() -> None:
    connector, api, client = setup()
    rows = await connector.read_entities(client, CAMPAIGNS)
    assert [r["campaign_id"] for r in rows] == [CAMPAIGN_IOS, CAMPAIGN_ANDROID, CAMPAIGN_SKY]
    ios, android, _sky = rows
    assert (ios["daily_budget"], ios["currency"], ios["smart_promotion_type"], ios["advantage_state"]) == (
        Decimal("50.000000000"),
        "USD",
        "SMART_APP_PROMOTION",
        "ADVANTAGE_PLUS_APP",
    )
    assert ios["promoted_app_ref"] == IOS_STORE_URL
    assert ios["updated_time"] == datetime(2026, 1, 5, 18, 15, tzinfo=UTC)
    assert json.loads(ios["config_json"])["daily_budget"] == "5000"  # Meta's value as sent
    assert (android["daily_budget"], android["advantage_state"], android["promoted_app_ref"]) == (
        None,
        "DISABLED",
        None,
    )
    assert all(r["source_tz"] == LA for r in rows)
    url = next(u for u in api.seen if "/campaigns" in u)
    fields = parse_qs(urlsplit(url).query)["fields"][0].split(",")
    assert {"smart_promotion_type", "advantage_state_info", "daily_budget", "promoted_object"} <= set(fields)


async def test_ad_sets_carry_bid_targeting_and_optimization_across_pages() -> None:
    connector, api, client = setup()
    rows = {r["adset_id"]: r for r in await connector.read_entities(client, ADSETS)}
    assert list(rows) == [ADSET_IOS, ADSET_ANDROID, ADSET_SKY]
    assert sum("/adsets" in u for u in api.seen) == 2  # page_size 2: the second page followed
    android, ios, sky = rows[ADSET_ANDROID], rows[ADSET_IOS], rows[ADSET_SKY]
    assert (android["daily_budget"], android["bid_amount"], android["bid_strategy"]) == (
        Decimal("25.500000000"),
        Decimal("1.500000000"),
        "LOWEST_COST_WITH_BID_CAP",
    )
    assert (android["optimization_event"], android["countries_json"], android["learning_stage"]) == (
        "PURCHASE",
        '["US"]',
        "LEARNING",
    )
    assert json.loads(android["attribution_spec_json"]) == [{"event_type": "CLICK_THROUGH", "window_days": 7}]
    assert (ios["countries_json"], ios["advantage_audience"], ios["daily_budget"]) == ('["TR","US"]', 1, None)
    assert json.loads(ios["targeting_json"])["geo_locations"] == {"countries": ["US", "TR"]}
    assert (sky["bid_constraints_json"], sky["effective_status"]) == (
        '{"roas_average_floor":15000}',
        "CAMPAIGN_PAUSED",
    )


async def test_ads_carry_their_ad_set_campaign_and_creative() -> None:
    connector, _api, client = setup()
    [ad] = await connector.read_entities(client, ADS)
    assert (ad["ad_id"], ad["adset_id"], ad["campaign_id"], ad["creative_id"]) == (
        AD_IOS,
        ADSET_IOS,
        CAMPAIGN_IOS,
        "120210000000099999",
    )


def test_budgets_are_divided_by_the_currency_offset() -> None:
    assert minor_amount({"b": "5000"}, "b", "USD") == Decimal("50.000000000")
    assert minor_amount({"b": "5000"}, "b", "JPY") == Decimal("5000.000000000")
    assert minor_amount({"b": ""}, "b", "USD") is None
    with pytest.raises(BadResponse):
        minor_amount({"b": "12.5"}, "b", "USD")


async def test_a_snapshot_is_one_pull_and_an_unchanged_one_writes_no_file(tmp_path: Path) -> None:
    connector, _api, client = setup()
    writer = LakeWriter(tmp_path / "lake", clock=Clock())
    first = await connector.pull_snapshot_to_lake(client, writer, CAMPAIGNS)
    assert (first.status, first.rows, first.account_id, first.stream) == (
        "written",
        3,
        DOCS_ACCOUNT,
        "campaigns",
    )
    [path] = list((tmp_path / "lake").rglob("*.parquet"))
    assert pq.read_table(path).column("campaign_id").to_pylist() == [
        CAMPAIGN_IOS,
        CAMPAIGN_ANDROID,
        CAMPAIGN_SKY,
    ]
    again = await connector.pull_snapshot_to_lake(client, writer, CAMPAIGNS)
    assert again.status == "unchanged"
    with pytest.raises(ValueError, match="not an entity stream"):
        await connector.pull_snapshot_to_lake(client, writer, CAMPAIGN_COUNTRY_DAILY)  # type: ignore[arg-type]


# --- activities --------------------------------------------------------------------------------------------


async def test_activities_are_read_by_account_days_with_old_and_new_values() -> None:
    connector, api, client = setup()
    rows = await connector.read_activities(client, date(2026, 1, 5), date(2026, 1, 6))
    url = next(u for u in api.seen if "/activities" in u)
    params = {k: v[0] for k, v in parse_qs(urlsplit(url).query).items()}
    # Los Angeles midnights of 01-05 and 01-07 (the window end is exclusive)
    assert (params["since"], params["until"]) == ("1767600000", "1767772800")
    assert [
        (r["source_date"].isoformat(), r["event_type"], r["old_value"], r["new_value"]) for r in rows
    ] == [
        ("2026-01-05", "update_campaign_budget", "4000", "5000"),
        ("2026-01-06", "update_ad_set_bid_amount", "100", "150"),
        ("2026-01-06", "update_ad_set_run_status", "Active", "Paused"),  # 07:30 UTC is 23:30 in LA
    ]
    assert rows[0]["effective_at"] == datetime(2026, 1, 5, 18, 15, tzinfo=UTC)
    assert all(len(r["activity_id"]) == 32 for r in rows)
    again = await connector.read_activities(client, date(2026, 1, 5), date(2026, 1, 6))
    assert [r["activity_id"] for r in again] == [r["activity_id"] for r in rows]  # stable without a Meta id


async def test_an_activity_window_is_one_pull_and_an_empty_one_still_replaces_its_days(
    tmp_path: Path,
) -> None:
    connector, _api, client = setup()
    writer = LakeWriter(tmp_path / "lake", clock=Clock())
    [record] = await connector.pull_activities_to_lake(client, writer, date(2026, 1, 5), date(2026, 1, 7))
    assert (record.status, record.rows, record.window_start, record.window_end) == (
        "written",
        4,
        date(2026, 1, 5),
        date(2026, 1, 7),
    )
    [empty] = await connector.pull_activities_to_lake(client, writer, date(2026, 1, 8), date(2026, 1, 8))
    assert (empty.rows, empty.window_start) == (0, date(2026, 1, 8))


def test_extra_data_without_values_keeps_the_raw_text() -> None:
    assert extra_values('{"old_value": {"a": 1}, "new_value": null}') == (
        '{"a":1}',
        None,
        '{"old_value": {"a": 1}, "new_value": null}',
    )
    assert extra_values("not json") == (None, None, "not json")
    assert extra_values(None) == (None, None, None)


def test_meta_times_need_an_offset() -> None:
    assert meta_time("2026-01-05T09:30:00-0800", "t") == datetime(2026, 1, 5, 17, 30, tzinfo=UTC)
    with pytest.raises(BadResponse):
        meta_time("2026-01-05 09:30", "t")


# --- live_get ----------------------------------------------------------------------------------------------


async def test_live_get_reads_a_campaign_with_its_budget_level_and_advantage_facts() -> None:
    connector, _api, client = setup()
    live = await connector.live_get(f"campaign/{CAMPAIGN_IOS}", client)
    assert (live.entity, live.read_at) == (f"campaign/{CAMPAIGN_IOS}", NOW)
    fields = live.fields
    assert (
        fields["status"],
        fields["daily_budget"],
        fields["daily_budget_minor"],
        fields["budget_level"],
    ) == (
        "ACTIVE",
        Decimal("50.000000000"),
        "5000",
        "campaign",
    )
    assert (fields["smart_promotion_type"], fields["advantage_state"], fields["currency"]) == (
        "SMART_APP_PROMOTION",
        "ADVANTAGE_PLUS_APP",
        "USD",
    )
    android = await connector.live_get(f"campaign/{CAMPAIGN_ANDROID}", client)
    assert android.fields["budget_level"] == "adset"


async def test_live_get_reads_an_ad_set_with_its_entire_targeting_and_an_ad() -> None:
    connector, _api, client = setup()
    adset = (await connector.live_get(f"adset/{ADSET_ANDROID}", client)).fields
    assert (adset["bid_amount"], adset["bid_amount_minor"], adset["countries"]) == (
        Decimal("1.500000000"),
        "150",
        ["US"],
    )
    assert adset["targeting"] == {"geo_locations": {"countries": ["us"]}, "age_min": 18}
    sky = (await connector.live_get(f"adset/{ADSET_SKY}", client)).fields
    assert (sky["roas_average_floor"], sky["bid_strategy"]) == ("15000", "LOWEST_COST_WITH_MIN_ROAS")
    ad = (await connector.live_get(f"ad/{AD_IOS}", client)).fields
    assert (ad["adset_id"], ad["campaign_id"], ad["status"]) == (ADSET_IOS, CAMPAIGN_IOS, "ACTIVE")


async def test_live_get_refuses_other_accounts_wrong_types_and_unknown_ids() -> None:
    other = FakeAccount(
        account_id="999999999999999",
        campaigns=[{"id": "555", "name": "Not ours", "status": "ACTIVE"}],
    )
    connector, _api, client = setup(other)
    with pytest.raises(EntityNotFoundError, match="not a campaign of ad account"):
        await connector.live_get("campaign/555", client)
    with pytest.raises(EntityNotFoundError):
        await connector.live_get(f"campaign/{ADSET_IOS}", client)  # an ad set asked as a campaign
    with pytest.raises(EntityNotFoundError):
        await connector.live_get("adset/1", client)
    for bad in ("campaign/", "ad_group/1", "adset/x1"):
        with pytest.raises(ValueError, match="campaign/<id>"):
            await connector.live_get(bad, client)
