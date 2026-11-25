# SPDX-License-Identifier: AGPL-3.0-only

"""Acceptance test for P4.18 (SP-09 Google Ads account spike).

Pins the real-account v26 probe findings against the connector code and write specs:
- ``CAMPAIGNS`` uses ``campaign.start_date_time`` / ``campaign.end_date_time`` (v26 removed ``start_date``
  and ``end_date``).
- ``CAMPAIGN_COUNTRY_DAILY`` queries ``user_location_view`` with ``user_location_view.country_criterion_id``
  and includes ``campaign.advertising_channel_type`` in SELECT (v26 rejects ``segments.geo_target_country``
  on ``FROM campaign`` for App campaigns).
- Attribution lookback derives the longest non-removed ``click_through_lookback_window_days`` capped at 90
  (real account has actions with 1, 7, 30 and 90 days → 90).
- ``change_event`` parses REST camelCase ``changedFields`` across App campaign resources and drops non-App
  campaign changes.
- Daily steady-state sync operation count stays far below the Explorer quota (2,880 ops/day).
- App ad group pause keeps its SP-09 warning and ``OPERATION_NOT_PERMITTED_FOR_CAMPAIGN_TYPE`` →
  ``manual_required`` fallback (no real ad-account mutation was run under U-02 / P4.19).
"""

from datetime import date

from mia.connectors.google_ads.connector import GoogleAdsConnector
from mia.connectors.google_ads.gaql import (
    CAMPAIGN_COUNTRY_DAILY,
    CAMPAIGNS,
    DATED_STREAMS,
    SNAPSHOT_STREAMS,
)
from mia.connectors.google_ads.history import change_rows, lookback_days
from mia.connectors.google_ads.writes import (
    MANUAL_CODES,
    SP09_WARNING,
    SPECS,
)


def test_v26_queries_avoid_removed_fields_and_use_user_location_view() -> None:
    campaigns_gaql = CAMPAIGNS.query()
    assert "campaign.start_date_time" in campaigns_gaql
    assert "campaign.end_date_time" in campaigns_gaql
    assert "campaign.start_date," not in campaigns_gaql
    assert "campaign.end_date," not in campaigns_gaql

    country_gaql = CAMPAIGN_COUNTRY_DAILY.query(date(2026, 11, 21), date(2026, 11, 23))
    assert "FROM user_location_view" in country_gaql
    assert "user_location_view.country_criterion_id" in country_gaql
    assert "campaign.advertising_channel_type" in country_gaql.split("FROM", 1)[0]
    assert "segments.geo_target_country" not in country_gaql


def test_attribution_lookback_and_change_event_scope_match_sp09_probe() -> None:
    actions = [
        {"status": "ENABLED", "click_through_lookback_window_days": 1},
        {"status": "ENABLED", "click_through_lookback_window_days": 7},
        {"status": "ENABLED", "click_through_lookback_window_days": 30},
        {"status": "ENABLED", "click_through_lookback_window_days": 90},
        {"status": "REMOVED", "click_through_lookback_window_days": 120},
    ]
    assert lookback_days(actions, 90) == 90

    event = {
        "changeEvent": {
            "resourceName": "customers/1234567890/changeEvents/1~0~0",
            "changeDateTime": "2026-11-21 10:00:00.000000",
            "changeResourceType": "CAMPAIGN_BUDGET",
            "changeResourceName": "customers/1234567890/campaignBudgets/10",
            "clientType": "GOOGLE_ADS_API",
            "userEmail": "ops@example.com",
            "resourceChangeOperation": "UPDATE",
            "changedFields": "amountMicros",
            "oldResource": {"campaignBudget": {"amountMicros": "10000000"}},
            "newResource": {"campaignBudget": {"amountMicros": "20000000"}},
            "campaign": "customers/1234567890/campaigns/20000000001",
        }
    }
    kept = change_rows(event, "Europe/Istanbul", {"20000000001"})
    assert len(kept) == 1
    assert kept[0]["field"] == "amount_micros"
    assert kept[0]["old_value"] == "10000000"
    assert kept[0]["new_value"] == "20000000"
    assert change_rows(event, "Europe/Istanbul", {"999999"}) == []


def test_explorer_quota_budget_and_ad_group_pause_guardrail() -> None:
    # Steady-state sync runs 4x/day for 3 snapshot + 5 dated streams + 1x/day change_events + attribution
    # lookback (3 streams) + geo constants = ~40 searchStream ops/day, < 2% of Explorer's 2,880 ops/day.
    per_run = len(SNAPSHOT_STREAMS) + len(DATED_STREAMS) + 1  # +1 for geo_target_constant
    daily_ops = per_run * 4 + 1 + 3
    assert daily_ops < 100
    rph = GoogleAdsConnector().spec.rate_limit.requests_per_hour
    assert rph is not None
    assert rph <= 100

    # SP-09 ad group pause remains guarded (never mutated live under U-02 / P4.19).
    assert ("google_ads", "set_status") in SPECS
    assert "SP-09" in SP09_WARNING
    assert "OPERATION_NOT_PERMITTED_FOR_CAMPAIGN_TYPE" in MANUAL_CODES
    assert "OPERATION_NOT_PERMITTED_FOR_AD_GROUP_TYPE" in MANUAL_CODES
