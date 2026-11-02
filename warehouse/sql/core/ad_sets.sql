-- SPDX-License-Identifier: AGPL-3.0-only
-- grain: one row per ad platform ad set, its newest snapshot
-- keys: platform, adset_id
-- Ad sets of Meta Ads (C-09, P4.11; keyed_upsert by pull time): budget, bid, optimization, targeting
-- countries and learning stage as Meta reports them. Budgets and bid_amount are amounts in the account
-- currency; bid_constraints is Meta's object as reported (unscaled). project_id comes from the ad set's campaign
-- binding (link.campaign_app, U-09).
-- Apple Ads ad groups (C-10, P4.12): bid strategy, default bid (bid_amount) and Search Match as Apple
-- reports them, amounts in their currency (Apple's acquisition goal stays in config); Apple keeps no budget
-- on an ad group.
-- TikTok Ads ad groups (C-11, P6.04): budget by budget_mode, bid type and bid_price (bid_amount), optimization
-- goal and event, billing event and the promoted app_id; the other bids and the location ids stay in config.
WITH snapshots AS (
    SELECT
        source, account_id, adset_id, campaign_id, adset_name, status, effective_status, daily_budget,
        lifetime_budget, bid_amount, currency, bid_strategy, bid_constraints_json, countries_json,
        advantage_audience, optimization_goal, optimization_event, billing_event, attribution_spec_json,
        learning_stage, promoted_app_ref, targeting_json, config_json, pulled_at, pull_id
    FROM raw.meta_ads__adsets
    UNION ALL BY NAME
    SELECT
        source, account_id, adgroup_id AS adset_id, campaign_id, adgroup_name AS adset_name, status,
        serving_status AS effective_status, default_bid AS bid_amount, currency, bid_strategy,
        search_match, targeting_json, config_json, pulled_at, pull_id
    FROM raw.apple_ads__adgroups
    UNION ALL BY NAME
    SELECT
        source, account_id, adgroup_id AS adset_id, campaign_id, adgroup_name AS adset_name, status,
        secondary_status AS effective_status, daily_budget, lifetime_budget, bid_amount, currency,
        bid_type AS bid_strategy, optimization_goal, optimization_event, billing_event, promoted_app_ref,
        config_json, pulled_at, pull_id
    FROM raw.tiktok_ads__adgroups
),
newest AS (
    SELECT *
    FROM snapshots
    QUALIFY row_number() OVER (PARTITION BY source, adset_id ORDER BY pulled_at DESC, pull_id DESC) = 1
)
SELECT
    n.source AS platform,
    n.account_id AS account_id,
    n.adset_id AS adset_id,
    n.campaign_id AS campaign_id,
    n.adset_name AS name,
    n.status AS status,
    n.effective_status AS effective_status,
    n.daily_budget AS daily_budget,
    n.lifetime_budget AS lifetime_budget,
    n.bid_amount AS bid_amount,
    n.currency AS currency,
    n.bid_strategy AS bid_strategy,
    n.search_match AS search_match,
    n.bid_constraints_json AS bid_constraints,
    CAST(json_extract_string(n.countries_json, '$[*]') AS VARCHAR[]) AS countries,
    n.advantage_audience AS advantage_audience,
    n.optimization_goal AS optimization_goal,
    n.optimization_event AS optimization_event,
    n.billing_event AS billing_event,
    n.attribution_spec_json AS attribution_setting,
    n.learning_stage AS learning_stage,
    n.promoted_app_ref AS promoted_app_ref,
    n.targeting_json AS targeting,
    n.config_json AS config,
    l.project_id AS project_id,
    n.pulled_at AS pulled_at,
    n.pull_id AS pull_id
FROM newest AS n
LEFT JOIN link.campaign_app AS l ON l.platform = n.source AND l.campaign_id = n.campaign_id
