-- SPDX-License-Identifier: AGPL-3.0-only
-- grain: one row per changed field of an ad entity: a platform change event, a snapshot diff or a MIA action
-- keys: platform, account_id, evidence, change_ref, entity_type, entity_id, field
-- Field change history of campaigns, ad sets / ad groups, ads and keywords (P7.05, SCD2 by change): the union
-- of three kinds of evidence, never merged or arbitrated with each other.
-- change_event: every row of core.ad_change_events (Google Ads change_event, Meta activities, Apple Ads
--   audit history): effective_at is the platform's own change time, actor and actor_type as the platform
--   reports them. entity_id is the id after the last '/' of the platform's reference (Google resource names);
--   entity_ref keeps the reference.
-- snapshot_diff: the daily entity snapshots (Google Ads campaigns and ad groups, Meta campaigns, ad sets and
--   ads, Apple Ads campaigns, ad groups and keywords, TikTok campaigns and ad groups). Every published pull is
--   one observation of every entity it lists (an unchanged pull reads its rows from data_pull_id, V-08). A
--   tracked field whose value differs from the entity's previous observation is one row: the change happened
--   in the interval (changed_after, observed_at], between the last observation with the old value and the
--   first with the new one; effective_at and the actor are unknown (NULL), so it is never an exact time.
--   The first observation of an entity is no change; an entity missing from a snapshot is no change either.
--   Tracked fields are the typed snapshot columns plus config_json (every field as the platform returned it),
--   so a field without its own column (e.g. a TikTok ROAS bid or an Apple Ads CPA goal) shows as config_json.
-- mia_action:<id>: every field an approved MIA write changed and its read-back confirmed (core.mia_actions,
--   copied from the action log of state.sqlite, P9.16): old_value and new_value are the live value before
--   and the proposed value, the change happened in (changed_after, observed_at], between sending the
--   request (or opening the manual step) and the read-back that settled it; read_back is that read-back's
--   audit note. A partially applied action lists only the fields its read-back confirmed. The same change
--   usually also appears as a change_event (actor_type api) and a snapshot_diff; they are not merged.
-- project_id comes from link.campaign_app (U-09). Values are the platforms' own values as text; nothing is
-- computed (U-01).
WITH pulls AS (
    SELECT source, stream, account_id, pull_id, data_pull_id, pulled_at
    FROM raw.published_pulls
    WHERE
        (source = 'google_ads' AND stream IN ('campaigns', 'ad_groups'))
        OR (source = 'meta_ads' AND stream IN ('campaigns', 'adsets', 'ads'))
        OR (source = 'apple_ads' AND stream IN ('campaigns', 'adgroups', 'keywords'))
        OR (source = 'tiktok_ads' AND stream IN ('campaigns', 'adgroups'))
),
snapshots AS (
    SELECT
        r.source, r.account_id, 'campaign' AS entity_type, r.campaign_id AS entity_id, r.campaign_id,
        CAST(NULL AS VARCHAR) AS ad_group_id, 'campaigns' AS stream, r.pull_id AS data_pull_id,
        [
            struct_pack(field := 'campaign_name', value := CAST(r.campaign_name AS VARCHAR)),
            struct_pack(field := 'status', value := CAST(r.status AS VARCHAR)),
            struct_pack(field := 'bidding_strategy_type', value := CAST(r.bidding_strategy_type AS VARCHAR)),
            struct_pack(
                field := 'bidding_strategy_goal_type', value := CAST(r.bidding_strategy_goal_type AS VARCHAR)
            ),
            struct_pack(field := 'daily_budget', value := CAST(r.daily_budget AS VARCHAR)),
            struct_pack(
                field := 'selective_optimization_json', value := CAST(r.selective_optimization_json AS VARCHAR)
            ),
            struct_pack(field := 'config_json', value := CAST(r.config_json AS VARCHAR))
        ] AS fields
    FROM raw.google_ads__campaigns AS r
    UNION ALL
    SELECT
        r.source, r.account_id, 'ad_group', r.ad_group_id, r.campaign_id, r.ad_group_id, 'ad_groups',
        r.pull_id,
        [
            struct_pack(field := 'ad_group_name', value := CAST(r.ad_group_name AS VARCHAR)),
            struct_pack(field := 'status', value := CAST(r.status AS VARCHAR)),
            struct_pack(field := 'ad_group_type', value := CAST(r.ad_group_type AS VARCHAR))
        ]
    FROM raw.google_ads__ad_groups AS r
    UNION ALL
    SELECT
        r.source, r.account_id, 'campaign', r.campaign_id, r.campaign_id, NULL, 'campaigns', r.pull_id,
        [
            struct_pack(field := 'campaign_name', value := CAST(r.campaign_name AS VARCHAR)),
            struct_pack(field := 'status', value := CAST(r.status AS VARCHAR)),
            struct_pack(field := 'effective_status', value := CAST(r.effective_status AS VARCHAR)),
            struct_pack(field := 'objective', value := CAST(r.objective AS VARCHAR)),
            struct_pack(field := 'bid_strategy', value := CAST(r.bid_strategy AS VARCHAR)),
            struct_pack(field := 'daily_budget', value := CAST(r.daily_budget AS VARCHAR)),
            struct_pack(field := 'lifetime_budget', value := CAST(r.lifetime_budget AS VARCHAR)),
            struct_pack(field := 'smart_promotion_type', value := CAST(r.smart_promotion_type AS VARCHAR)),
            struct_pack(field := 'advantage_state', value := CAST(r.advantage_state AS VARCHAR)),
            struct_pack(field := 'config_json', value := CAST(r.config_json AS VARCHAR))
        ]
    FROM raw.meta_ads__campaigns AS r
    UNION ALL
    SELECT
        r.source, r.account_id, 'adset', r.adset_id, r.campaign_id, r.adset_id, 'adsets', r.pull_id,
        [
            struct_pack(field := 'adset_name', value := CAST(r.adset_name AS VARCHAR)),
            struct_pack(field := 'status', value := CAST(r.status AS VARCHAR)),
            struct_pack(field := 'effective_status', value := CAST(r.effective_status AS VARCHAR)),
            struct_pack(field := 'daily_budget', value := CAST(r.daily_budget AS VARCHAR)),
            struct_pack(field := 'lifetime_budget', value := CAST(r.lifetime_budget AS VARCHAR)),
            struct_pack(field := 'bid_amount', value := CAST(r.bid_amount AS VARCHAR)),
            struct_pack(field := 'bid_strategy', value := CAST(r.bid_strategy AS VARCHAR)),
            struct_pack(field := 'bid_constraints_json', value := CAST(r.bid_constraints_json AS VARCHAR)),
            struct_pack(field := 'billing_event', value := CAST(r.billing_event AS VARCHAR)),
            struct_pack(field := 'optimization_goal', value := CAST(r.optimization_goal AS VARCHAR)),
            struct_pack(field := 'optimization_event', value := CAST(r.optimization_event AS VARCHAR)),
            struct_pack(field := 'countries_json', value := CAST(r.countries_json AS VARCHAR)),
            struct_pack(field := 'advantage_audience', value := CAST(r.advantage_audience AS VARCHAR)),
            struct_pack(field := 'attribution_spec_json', value := CAST(r.attribution_spec_json AS VARCHAR)),
            struct_pack(field := 'learning_stage', value := CAST(r.learning_stage AS VARCHAR)),
            struct_pack(field := 'targeting_json', value := CAST(r.targeting_json AS VARCHAR)),
            struct_pack(field := 'config_json', value := CAST(r.config_json AS VARCHAR))
        ]
    FROM raw.meta_ads__adsets AS r
    UNION ALL
    SELECT
        r.source, r.account_id, 'ad', r.ad_id, r.campaign_id, r.adset_id, 'ads', r.pull_id,
        [
            struct_pack(field := 'ad_name', value := CAST(r.ad_name AS VARCHAR)),
            struct_pack(field := 'status', value := CAST(r.status AS VARCHAR)),
            struct_pack(field := 'effective_status', value := CAST(r.effective_status AS VARCHAR)),
            struct_pack(field := 'creative_id', value := CAST(r.creative_id AS VARCHAR)),
            struct_pack(field := 'config_json', value := CAST(r.config_json AS VARCHAR))
        ]
    FROM raw.meta_ads__ads AS r
    UNION ALL
    SELECT
        r.source, r.account_id, 'campaign', r.campaign_id, r.campaign_id, NULL, 'campaigns', r.pull_id,
        [
            struct_pack(field := 'campaign_name', value := CAST(r.campaign_name AS VARCHAR)),
            struct_pack(field := 'status', value := CAST(r.status AS VARCHAR)),
            struct_pack(field := 'serving_status', value := CAST(r.serving_status AS VARCHAR)),
            struct_pack(field := 'display_status', value := CAST(r.display_status AS VARCHAR)),
            struct_pack(field := 'daily_budget', value := CAST(r.daily_budget AS VARCHAR)),
            struct_pack(field := 'lifetime_budget', value := CAST(r.lifetime_budget AS VARCHAR)),
            struct_pack(field := 'countries_json', value := CAST(r.countries_json AS VARCHAR)),
            struct_pack(field := 'supply_sources_json', value := CAST(r.supply_sources_json AS VARCHAR)),
            struct_pack(field := 'start_time', value := CAST(r.start_time AS VARCHAR)),
            struct_pack(field := 'end_time', value := CAST(r.end_time AS VARCHAR)),
            struct_pack(field := 'deleted', value := CAST(r.deleted AS VARCHAR)),
            struct_pack(field := 'config_json', value := CAST(r.config_json AS VARCHAR))
        ]
    FROM raw.apple_ads__campaigns AS r
    UNION ALL
    SELECT
        r.source, r.account_id, 'adgroup', r.adgroup_id, r.campaign_id, r.adgroup_id, 'adgroups', r.pull_id,
        [
            struct_pack(field := 'adgroup_name', value := CAST(r.adgroup_name AS VARCHAR)),
            struct_pack(field := 'status', value := CAST(r.status AS VARCHAR)),
            struct_pack(field := 'serving_status', value := CAST(r.serving_status AS VARCHAR)),
            struct_pack(field := 'display_status', value := CAST(r.display_status AS VARCHAR)),
            struct_pack(field := 'bid_strategy', value := CAST(r.bid_strategy AS VARCHAR)),
            struct_pack(field := 'default_bid', value := CAST(r.default_bid AS VARCHAR)),
            struct_pack(field := 'search_match', value := CAST(r.search_match AS VARCHAR)),
            struct_pack(field := 'pricing_model', value := CAST(r.pricing_model AS VARCHAR)),
            struct_pack(field := 'targeting_json', value := CAST(r.targeting_json AS VARCHAR)),
            struct_pack(field := 'start_time', value := CAST(r.start_time AS VARCHAR)),
            struct_pack(field := 'end_time', value := CAST(r.end_time AS VARCHAR)),
            struct_pack(field := 'deleted', value := CAST(r.deleted AS VARCHAR)),
            struct_pack(field := 'config_json', value := CAST(r.config_json AS VARCHAR))
        ]
    FROM raw.apple_ads__adgroups AS r
    UNION ALL
    SELECT
        r.source, r.account_id, 'keyword', r.keyword_id, r.campaign_id, r.adgroup_id, 'keywords', r.pull_id,
        [
            struct_pack(field := 'text', value := CAST(r.text AS VARCHAR)),
            struct_pack(field := 'match_type', value := CAST(r.match_type AS VARCHAR)),
            struct_pack(field := 'status', value := CAST(r.status AS VARCHAR)),
            struct_pack(field := 'bid', value := CAST(r.bid AS VARCHAR)),
            struct_pack(field := 'deleted', value := CAST(r.deleted AS VARCHAR)),
            struct_pack(field := 'config_json', value := CAST(r.config_json AS VARCHAR))
        ]
    FROM raw.apple_ads__keywords AS r
    UNION ALL
    SELECT
        r.source, r.account_id, 'campaign', r.campaign_id, r.campaign_id, NULL, 'campaigns', r.pull_id,
        [
            struct_pack(field := 'campaign_name', value := CAST(r.campaign_name AS VARCHAR)),
            struct_pack(field := 'status', value := CAST(r.status AS VARCHAR)),
            struct_pack(field := 'secondary_status', value := CAST(r.secondary_status AS VARCHAR)),
            struct_pack(field := 'objective', value := CAST(r.objective AS VARCHAR)),
            struct_pack(field := 'budget_mode', value := CAST(r.budget_mode AS VARCHAR)),
            struct_pack(field := 'daily_budget', value := CAST(r.daily_budget AS VARCHAR)),
            struct_pack(field := 'lifetime_budget', value := CAST(r.lifetime_budget AS VARCHAR)),
            struct_pack(field := 'budget_optimize_on', value := CAST(r.budget_optimize_on AS VARCHAR)),
            struct_pack(field := 'config_json', value := CAST(r.config_json AS VARCHAR))
        ]
    FROM raw.tiktok_ads__campaigns AS r
    UNION ALL
    SELECT
        r.source, r.account_id, 'adgroup', r.adgroup_id, r.campaign_id, r.adgroup_id, 'adgroups', r.pull_id,
        [
            struct_pack(field := 'adgroup_name', value := CAST(r.adgroup_name AS VARCHAR)),
            struct_pack(field := 'status', value := CAST(r.status AS VARCHAR)),
            struct_pack(field := 'secondary_status', value := CAST(r.secondary_status AS VARCHAR)),
            struct_pack(field := 'budget_mode', value := CAST(r.budget_mode AS VARCHAR)),
            struct_pack(field := 'daily_budget', value := CAST(r.daily_budget AS VARCHAR)),
            struct_pack(field := 'lifetime_budget', value := CAST(r.lifetime_budget AS VARCHAR)),
            struct_pack(field := 'bid_type', value := CAST(r.bid_type AS VARCHAR)),
            struct_pack(field := 'bid_amount', value := CAST(r.bid_amount AS VARCHAR)),
            struct_pack(field := 'conversion_bid_price', value := CAST(r.conversion_bid_price AS VARCHAR)),
            struct_pack(field := 'optimization_goal', value := CAST(r.optimization_goal AS VARCHAR)),
            struct_pack(field := 'optimization_event', value := CAST(r.optimization_event AS VARCHAR)),
            struct_pack(field := 'billing_event', value := CAST(r.billing_event AS VARCHAR)),
            struct_pack(field := 'location_ids_json', value := CAST(r.location_ids_json AS VARCHAR)),
            struct_pack(field := 'config_json', value := CAST(r.config_json AS VARCHAR))
        ]
    FROM raw.tiktok_ads__adgroups AS r
),
observations AS (
    -- one observation of an entity per published pull that lists it
    SELECT
        s.source, s.account_id, s.entity_type, s.entity_id, s.campaign_id, s.ad_group_id, p.pull_id,
        p.pulled_at, unnest(s.fields, recursive := true)
    FROM pulls AS p
    JOIN snapshots AS s
        ON s.source = p.source AND s.stream = p.stream AND s.account_id = p.account_id
        AND s.data_pull_id = p.data_pull_id
),
sequenced AS (
    SELECT
        *,
        lag(value) OVER w AS old_value,
        lag(pulled_at) OVER w AS changed_after,
        row_number() OVER w AS observation
    FROM observations
    WINDOW w AS (
        PARTITION BY source, account_id, entity_type, entity_id, field ORDER BY pulled_at, pull_id
    )
),
snapshot_diffs AS (
    SELECT
        source AS platform,
        account_id,
        entity_type,
        entity_id,
        CAST(NULL AS VARCHAR) AS entity_ref,
        campaign_id,
        ad_group_id,
        field,
        old_value,
        value AS new_value,
        'UPDATE' AS operation,
        CAST(NULL AS TIMESTAMPTZ) AS effective_at,
        changed_after,
        pulled_at AS observed_at,
        CAST(NULL AS VARCHAR) AS actor_type,
        CAST(NULL AS VARCHAR) AS actor,
        CAST(NULL AS VARCHAR) AS client_type,
        'snapshot_diff' AS evidence,
        pull_id AS change_ref,
        CAST(NULL AS VARCHAR) AS read_back,
        pulled_at,
        pull_id
    FROM sequenced
    WHERE observation > 1 AND value IS DISTINCT FROM old_value
),
change_events AS (
    SELECT
        platform,
        account_id,
        entity_type,
        regexp_extract(entity, '[^/]+$') AS entity_id,
        entity AS entity_ref,
        campaign_id,
        ad_group_id,
        field,
        old_value,
        new_value,
        operation,
        effective_at,
        CAST(NULL AS TIMESTAMPTZ) AS changed_after,
        pulled_at AS observed_at,
        actor_type,
        actor,
        client_type,
        'change_event' AS evidence,
        change_event_id AS change_ref,
        CAST(NULL AS VARCHAR) AS read_back,
        pulled_at,
        pull_id
    FROM core.ad_change_events
),
mia_actions AS (
    SELECT
        a.platform,
        l.account_id,
        a.entity_type,
        a.entity_id,
        CAST(NULL AS VARCHAR) AS entity_ref,
        a.campaign_id,
        CASE WHEN a.entity_type IN ('ad_group', 'adset', 'adgroup') THEN a.entity_id END AS ad_group_id,
        a.field,
        a.old_value,
        a.new_value,
        CASE WHEN a.action_type IN ('keywords_add', 'negative_keywords_add') THEN 'CREATE' ELSE 'UPDATE' END
            AS operation,
        CAST(NULL AS TIMESTAMPTZ) AS effective_at,
        a.sent_at AS changed_after,
        a.applied_at AS observed_at,
        'api' AS actor_type,
        CAST(NULL AS VARCHAR) AS actor,
        'mia' AS client_type,
        'mia_action:' || a.action_id AS evidence,
        a.action_id AS change_ref,
        a.read_back,
        a.applied_at AS pulled_at,
        CAST(NULL AS VARCHAR) AS pull_id
    FROM core.mia_actions AS a
    LEFT JOIN link.campaign_app AS l ON l.platform = a.platform AND l.campaign_id = a.campaign_id
),
changes AS (
    SELECT * FROM change_events
    UNION ALL BY NAME
    SELECT * FROM snapshot_diffs
    UNION ALL BY NAME
    SELECT * FROM mia_actions
)
SELECT
    c.platform, c.account_id, c.entity_type, c.entity_id, c.entity_ref, c.campaign_id, c.ad_group_id,
    c.field, c.old_value, c.new_value, c.operation, c.effective_at, c.changed_after, c.observed_at,
    c.actor_type, c.actor, c.client_type, c.evidence, c.change_ref, c.read_back, l.project_id AS project_id,
    c.pulled_at, c.pull_id
FROM changes AS c
LEFT JOIN link.campaign_app AS l ON l.platform = c.platform AND l.campaign_id = c.campaign_id
