# SPDX-License-Identifier: AGPL-3.0-only

"""C-08 Google Ads history (P4.09): ``change_event`` (time-ordered pages under Google's LIMIT, App campaign
filter, one row per changed field, the account's time zone), the attribution lookback from the conversion
actions, the monthly deep reconciliation and ``live_get``."""

from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import pyarrow.parquet as pq
import pytest

from mia.connectors.base import (
    BadResponse,
    Cursor,
    ReplacementMode,
    attribution_window,
    deep_reconcile_window,
    make_client,
)
from mia.connectors.base.http import HttpClient
from mia.connectors.google_ads import (
    CHANGE_EVENTS_STREAM,
    DATED_STREAMS,
    EntityNotFoundError,
    GoogleAdsConnector,
)
from mia.connectors.google_ads.fake import (
    CHANGE_EVENTS,
    FakeAccount,
    FakeGoogleAdsApi,
    docs_credential,
    docs_sample,
    queries_for,
)
from mia.connectors.google_ads.gaql import APP_FILTER, CONVERSION_ACTIONS
from mia.connectors.google_ads.history import changed_paths, local_moment, lookback_days
from mia.lake.writer import LakeWriter

NOW = datetime(2026, 1, 10, 18, 0, tzinfo=UTC)
TODAY = date(2026, 4, 30)
CONVERSION_STREAMS = ("conversions_daily", "conversion_lag_daily", "asset_perf_daily")


class Clock:
    def __init__(self, start: datetime = NOW) -> None:
        self.now = start

    def __call__(self) -> datetime:
        self.now += timedelta(minutes=1)
        return self.now


def setup(account: FakeAccount | None = None) -> tuple[GoogleAdsConnector, FakeGoogleAdsApi, HttpClient]:
    api = FakeGoogleAdsApi(accounts=[account or docs_sample()])
    connector = GoogleAdsConnector(docs_credential(), transport=api, now=lambda: NOW)
    return connector, api, make_client(connector.egress_domains, api)


# --- declaration -------------------------------------------------------------------------------------------


def test_change_history_is_a_daily_30_day_stream_replacing_account_days() -> None:
    declared = GoogleAdsConnector().spec.stream(CHANGE_EVENTS_STREAM)
    assert declared.cursor is Cursor.DATE_WINDOW
    assert (declared.replacement.mode, declared.replacement.scope) == (
        ReplacementMode.REPLACE_SCOPE,
        ("account", "source_date"),
    )
    assert declared.schedule.every == timedelta(days=1)  # V-06: at least daily
    assert (declared.retention_window_days, declared.backfill_depth_days) == (30, 29)
    assert declared.restatement_days >= 1
    assert "Editor" in declared.caveats


def test_conversion_streams_declare_the_lookback_and_every_day_stream_a_monthly_deep_reconciliation() -> None:
    spec = GoogleAdsConnector().spec
    for stream in DATED_STREAMS:
        declared = spec.stream(stream.name)
        assert (declared.deep_reconcile.every_days, declared.deep_reconcile.depth_days) == (30, 90)
        expected = 90 if stream.name in CONVERSION_STREAMS else None
        assert declared.attribution_lookback_days == expected
        assert "P4.09" not in declared.caveats


# --- change history ----------------------------------------------------------------------------------------


async def test_change_events_are_one_row_per_field_in_utc_for_app_campaigns_only() -> None:
    connector, api, client = setup()
    rows = await connector.read_change_events(client, date(2026, 1, 5), date(2026, 1, 7))
    assert [(r["campaign_id"], r["field"], r["old_value"], r["new_value"]) for r in rows] == [
        ("222", "amount_micros", "50000000", "75500000"),
        ("111", "name", "MW iOS", "MW iOS installs"),
        ("111", "target_cpa.target_cpa_micros", "2000000", "2500000"),
        ("333", "status", "ENABLED", "PAUSED"),
        ("222", "name", None, "Android group"),
        ("222", "status", None, "ENABLED"),
    ]
    budget, name = rows[0], rows[1]
    # New York local times → UTC (V-03); the day is the account's own day
    assert budget["effective_at"] == datetime(2026, 1, 5, 14, 30, tzinfo=UTC)
    assert (budget["source_date"], budget["source_tz"]) == (date(2026, 1, 5), "America/New_York")
    assert name["effective_at"] == datetime(2026, 1, 6, 19, 5, 12, 250000, tzinfo=UTC)
    assert name["change_date_time"] == "2026-01-06 14:05:12.25"  # as Google reports it
    assert (budget["client_type"], budget["user_email"], budget["operation"]) == (
        "GOOGLE_ADS_WEB_CLIENT",
        "owner@example.com",
        "UPDATE",
    )
    assert rows[-1]["ad_group_id"] == "5002"
    [query] = queries_for(api, "change_event")
    assert "change_event.change_date_time >= '2026-01-05 00:00:00.000000'" in query
    assert "change_event.change_date_time < '2026-01-08 00:00:00.000000'" in query
    assert query.endswith("ORDER BY change_event.change_date_time LIMIT 10000")


async def test_a_full_page_is_continued_from_its_last_change_time_without_duplicates() -> None:
    connector, api, client = setup()
    connector.change_event_limit = 2
    rows = await connector.read_change_events(client, date(2026, 1, 5), date(2026, 1, 7))
    assert len({r["change_event_id"] for r in rows}) == 4
    assert len(rows) == 6
    queries = queries_for(api, "change_event")
    assert len(queries) == 5  # each full page resumes at its last change time (inclusive)
    assert "change_event.change_date_time >= '2026-01-06 14:05:12.250000'" in queries[1]


async def test_more_changes_at_one_moment_than_a_page_holds_is_a_bad_response() -> None:
    account = docs_sample()
    same = account.rows[CHANGE_EVENTS][0]
    account.rows[CHANGE_EVENTS] = [
        {**same, "change_event.resource_name": f"{same['change_event.resource_name']}-{i}"} for i in range(3)
    ]
    connector, _, client = setup(account)
    connector.change_event_limit = 2
    with pytest.raises(BadResponse, match="cannot be read in full"):
        await connector.read_change_events(client, date(2026, 1, 5), date(2026, 1, 5))


async def test_change_events_pull_replaces_each_window_even_when_empty(tmp_path: Path) -> None:
    connector, _, client = setup()
    writer = LakeWriter(tmp_path, clock=Clock())
    [empty] = await connector.pull_change_events_to_lake(
        client, writer, date(2025, 12, 20), date(2025, 12, 30)
    )
    assert (empty.window_start, empty.window_end, empty.rows) == (date(2025, 12, 20), date(2025, 12, 30), 0)
    # P11.42: a window reaching beyond Google's 30 days starts at the first whole account day inside them
    # (NOW is 13:00 on 2026-01-10 in New York: 2025-12-11 13:10 is the edge)
    records = await connector.pull_change_events_to_lake(client, writer, date(2025, 12, 1), date(2026, 1, 7))
    assert [(r.window_start, r.window_end, r.rows) for r in records] == [
        (date(2025, 12, 12), date(2026, 1, 7), 6)
    ]
    table = pq.read_table(records[0].files[0].absolute(tmp_path))
    assert str(table.schema.field("effective_at").type) == "timestamp[us, tz=UTC]"
    [again] = await connector.pull_change_events_to_lake(client, writer, date(2025, 12, 12), date(2026, 1, 7))
    assert again.status == "unchanged"  # V-08


@pytest.mark.parametrize(
    ("mask", "paths"),
    [
        ("status,targetCpa.targetCpaMicros", ["status", "target_cpa.target_cpa_micros"]),
        ({"paths": ["amountMicros"]}, ["amount_micros"]),
        (["name", "name"], ["name"]),
        (None, []),
        ("", []),
    ],
)
def test_changed_fields_are_read_as_snake_case_paths(mask: object, paths: list[str]) -> None:
    assert changed_paths(mask) == paths


def test_a_change_without_changed_fields_is_one_row_and_bad_times_are_rejected() -> None:
    from mia.connectors.google_ads.fake import nest
    from mia.connectors.google_ads.history import change_rows

    removed = nest(
        {
            "change_event.resource_name": "customers/1/changeEvents/9",
            "change_event.change_date_time": "2026-03-08 02:30:00",
            "change_event.change_resource_type": "ASSET",
            "change_event.resource_change_operation": "REMOVE",
        }
    )
    [row] = change_rows(removed, "UTC", frozenset({"111"}))
    assert (row["field"], row["campaign_id"], row["old_value"]) == (None, None, None)  # account level kept
    assert local_moment("2026-03-08 02:30:00") == datetime(2026, 3, 8, 2, 30)  # noqa: DTZ001
    with pytest.raises(BadResponse):
        local_moment("2026-03-08T02:30:00Z")
    with pytest.raises(BadResponse):
        change_rows(removed, "Mars/Olympus", None)


# --- attribution lookback ----------------------------------------------------------------------------------


def test_lookback_is_the_longest_click_through_window_of_the_actions_not_removed() -> None:
    actions: list[dict[str, Any]] = [
        {"status": "ENABLED", "click_through_lookback_window_days": 30},
        {"status": "REMOVED", "click_through_lookback_window_days": 90},
        {"status": "HIDDEN", "click_through_lookback_window_days": 45},
        {"status": "ENABLED", "click_through_lookback_window_days": None},
    ]
    assert lookback_days(actions, 90) == 45
    assert lookback_days([{"status": "ENABLED", "click_through_lookback_window_days": 120}], 90) == 90
    assert lookback_days([], 90) == 90


def test_attribution_window_starts_after_the_restatement_window() -> None:
    assert attribution_window(30, restatement_days=3, backfill_depth_days=1125, today=TODAY) == (
        TODAY - timedelta(days=30),
        TODAY - timedelta(days=4),
    )
    assert attribution_window(3, restatement_days=3, backfill_depth_days=1125, today=TODAY) is None
    assert attribution_window(90, restatement_days=1, backfill_depth_days=29, today=TODAY) == (
        TODAY - timedelta(days=29),
        TODAY - timedelta(days=2),
    )
    with pytest.raises(ValueError, match="negative"):
        attribution_window(-1, restatement_days=3, backfill_depth_days=10, today=TODAY)


async def test_attribution_pull_rereads_the_conversion_streams_inside_the_actions_lookback(
    tmp_path: Path,
) -> None:
    connector, _, client = setup()
    writer = LakeWriter(tmp_path, clock=Clock())
    assert await connector.attribution_lookback(client) == 90  # action 902 counts 90 days after a click
    records = await connector.pull_attribution_to_lake(client, writer, TODAY)
    assert {r.stream for r in records} == set(CONVERSION_STREAMS)
    for stream in CONVERSION_STREAMS:
        windows = [(r.window_start, r.window_end) for r in records if r.stream == stream]
        assert windows[0][0] == TODAY - timedelta(days=90)
        assert windows[-1][1] == TODAY - timedelta(days=4)
        assert len(windows) == 3  # 87 days in 31-day requests

    # the 90-day action is removed: the window follows the remaining 30-day actions
    account = docs_sample()
    account.rows[CONVERSION_ACTIONS.name] = [
        {**a, "conversion_action.status": "REMOVED"} if a["conversion_action.id"] == "902" else a
        for a in account.rows[CONVERSION_ACTIONS.name]
    ]
    connector, _, client = setup(account)
    assert await connector.attribution_lookback(client) == 30
    records = await connector.pull_attribution_to_lake(
        client, LakeWriter(tmp_path / "b", clock=Clock()), TODAY
    )
    assert {(r.window_start, r.window_end) for r in records} == {
        (TODAY - timedelta(days=30), TODAY - timedelta(days=4))
    }


# --- deep reconciliation -----------------------------------------------------------------------------------


def test_deep_reconciliation_is_due_every_30_days_and_reads_the_last_90() -> None:
    kwargs: dict[str, Any] = {"every_days": 30, "depth_days": 90, "backfill_depth_days": 1125, "today": TODAY}
    window = (TODAY - timedelta(days=90), TODAY)
    assert deep_reconcile_window(None, **kwargs) == window
    assert deep_reconcile_window(TODAY - timedelta(days=30), **kwargs) == window
    assert deep_reconcile_window(TODAY - timedelta(days=29), **kwargs) is None
    assert deep_reconcile_window(None, **{**kwargs, "backfill_depth_days": 10}) == (
        TODAY - timedelta(days=10),
        TODAY,
    )
    with pytest.raises(ValueError, match="positive"):
        deep_reconcile_window(None, **{**kwargs, "every_days": 0})


async def test_deep_reconciliation_rereads_every_day_stream_when_due(tmp_path: Path) -> None:
    connector, _, client = setup()
    writer = LakeWriter(tmp_path, clock=Clock())
    assert (
        await connector.pull_deep_reconcile_to_lake(client, writer, TODAY, TODAY - timedelta(days=10)) == []
    )
    records = await connector.pull_deep_reconcile_to_lake(client, writer, TODAY, TODAY - timedelta(days=31))
    assert {r.stream for r in records} == {s.name for s in DATED_STREAMS}
    assert CHANGE_EVENTS_STREAM not in {r.stream for r in records}
    for stream in DATED_STREAMS:
        windows = [(r.window_start, r.window_end) for r in records if r.stream == stream.name]
        assert (windows[0][0], windows[-1][1]) == (TODAY - timedelta(days=90), TODAY)


# --- live_get ----------------------------------------------------------------------------------------------


async def test_live_get_reads_an_app_campaign_with_budget_bidding_and_locations() -> None:
    connector, api, client = setup()
    live = await connector.live_get("campaign/111", client)
    assert live.entity == "campaign/111"
    assert live.read_at == NOW
    fields = live.fields
    assert (fields["status"], fields["bidding_strategy_type"], str(fields["target_cpa"])) == (
        "ENABLED",
        "TARGET_CPA",
        "2.500000000",
    )
    assert (str(fields["daily_budget"]), fields["budget_explicitly_shared"], fields["currency"]) == (
        "50.000000000",
        False,
        "USD",
    )
    assert fields["budget_resource"] == "customers/1234567890/campaignBudgets/8001"
    assert fields["locations"] == [
        {"geo_target_constant": "geoTargetConstants/2840", "country": "US", "negative": False},
        {"geo_target_constant": "geoTargetConstants/2792", "country": "TR", "negative": True},
    ]
    assert fields["countries"] == ["US"]  # targeted countries only, not the excluded TR
    assert fields["advertising_channel_sub_type"] == "APP_CAMPAIGN"
    [campaign_query] = [q for q in api.queries if " FROM campaign WHERE " in q and "campaign.id = 111" in q]
    assert APP_FILTER in campaign_query
    [locations] = queries_for(api, "campaign_criterion")
    assert "campaign_criterion.type = 'LOCATION'" in locations


async def test_live_get_reads_an_ad_group_and_refuses_anything_else() -> None:
    connector, _, client = setup()
    live = await connector.live_get("ad_group/5002", client)
    assert dict(live.fields) == {
        "ad_group_id": "5002",
        "campaign_id": "222",
        "name": "Android group",
        "status": "ENABLED",
        "advertising_channel_sub_type": "APP_CAMPAIGN",
        "bidding_strategy_goal_type": "OPTIMIZE_IN_APP_CONVERSIONS_TARGET_CONVERSION_COST",
    }
    ad = await connector.live_get("ad/7001", client)
    assert dict(ad.fields) == {
        "ad_id": "7001",
        "ad_group_id": "5001",
        "campaign_id": "111",
        "status": "ENABLED",
        "advertising_channel_sub_type": "APP_CAMPAIGN",
        "bidding_strategy_goal_type": "OPTIMIZE_INSTALLS_TARGET_INSTALL_COST",
    }
    with pytest.raises(EntityNotFoundError):
        await connector.live_get("ad/1", client)
    with pytest.raises(EntityNotFoundError):
        await connector.live_get("campaign/999", client)
    with pytest.raises(EntityNotFoundError):
        await connector.live_get("ad_group/1", client)
    for bad in ("campaign/abc", "keyword/1", "campaign/1 OR 1=1", "ad/x"):
        with pytest.raises(ValueError, match="not campaign"):
            await connector.live_get(bad, client)
