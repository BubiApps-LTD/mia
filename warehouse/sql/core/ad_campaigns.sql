-- SPDX-License-Identifier: AGPL-3.0-only
-- grain: one row per ad platform campaign, its newest snapshot
-- keys: platform, campaign_id
-- Campaign entities of the four ad networks (keyed_upsert by pull time). promoted_app_ref is the key the
-- network itself reports for the promoted app (V-07); project_id comes from link.campaign_app (U-09).
-- Google Ads (P4.08) adds its bidding strategy type and campaign budget; Meta Ads (P4.11) its objective,
-- bid strategy, campaign budget and the Advantage+ facts. budget_level says where the network keeps the
-- budget: Google always on the campaign; Meta on the campaign when it has one (Advantage campaign budget),
-- else on its ad sets. Apple Ads (P4.12) adds the campaign's daily and total budget (always on the campaign)
-- and its countries or regions; promoted_app_ref is the Adam ID Apple reports. TikTok Ads (P6.04) adds its
-- objective and the campaign budget by budget_mode (on the campaign when it has one, else on its ad
-- groups); promoted_app_ref is the app_id TikTok reports.
WITH snapshots AS (
    SELECT
        source, account_id, campaign_id, campaign_name, status, promoted_app_ref, daily_budget,
        lifetime_budget, currency, CASE WHEN config_json IS NOT NULL THEN 'campaign' END AS budget_level,
        CAST(json_extract_string(countries_json, '$[*]') AS VARCHAR[]) AS countries, pulled_at, pull_id
    FROM raw.apple_ads__campaigns
    UNION ALL BY NAME
    SELECT
        source, account_id, campaign_id, campaign_name, status, promoted_app_ref,
        bidding_strategy_type AS bid_strategy, daily_budget, currency, 'campaign' AS budget_level,
        pulled_at, pull_id
    FROM raw.google_ads__campaigns
    UNION ALL BY NAME
    SELECT
        source, account_id, campaign_id, campaign_name, status, promoted_app_ref, objective, bid_strategy,
        daily_budget, lifetime_budget, currency,
        CASE
            WHEN daily_budget IS NOT NULL OR lifetime_budget IS NOT NULL THEN 'campaign'
            WHEN config_json IS NOT NULL THEN 'adset'
        END AS budget_level,
        smart_promotion_type, advantage_state, pulled_at, pull_id
    FROM raw.meta_ads__campaigns
    UNION ALL BY NAME
    SELECT
        source, account_id, campaign_id, campaign_name, status, promoted_app_ref, objective, daily_budget,
        lifetime_budget, currency,
        CASE
            WHEN daily_budget IS NOT NULL OR lifetime_budget IS NOT NULL THEN 'campaign'
            WHEN config_json IS NOT NULL THEN 'adset'
        END AS budget_level,
        pulled_at, pull_id
    FROM raw.tiktok_ads__campaigns
),
newest AS (
    SELECT *
    FROM snapshots
    QUALIFY row_number() OVER (PARTITION BY source, campaign_id ORDER BY pulled_at DESC, pull_id DESC) = 1
)
SELECT
    n.source AS platform,
    n.account_id AS account_id,
    n.campaign_id AS campaign_id,
    n.campaign_name AS name,
    n.status AS status,
    n.objective AS objective,
    n.bid_strategy AS bid_strategy,
    n.daily_budget AS daily_budget,
    n.lifetime_budget AS lifetime_budget,
    n.currency AS currency,
    n.budget_level AS budget_level,
    n.smart_promotion_type AS smart_promotion_type,
    n.advantage_state AS advantage_state,
    n.countries AS countries,
    n.promoted_app_ref AS promoted_app_ref,
    l.project_id AS project_id,
    n.pulled_at AS pulled_at,
    n.pull_id AS pull_id
FROM newest AS n
LEFT JOIN link.campaign_app AS l ON l.platform = n.source AND l.campaign_id = n.campaign_id
