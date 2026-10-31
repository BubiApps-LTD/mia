-- SPDX-License-Identifier: AGPL-3.0-only
-- grain: one row per ad platform account and conversion action, its newest snapshot
-- keys: platform, account_id, conversion_action_id
-- Google Ads conversion actions and their settings (C-08, keyed_upsert by pull time; older snapshots stay in
-- raw). optimized_by_campaign_ids lists the App campaigns whose selective optimization names the action, from
-- their newest snapshot. project_id is the project of those campaigns when they agree (link.campaign_app),
-- else NULL (an action of several projects or of none is unassigned, U-09).
WITH snapshots AS (
    SELECT
        source, account_id, conversion_action_id, name, status, type, category, origin, primary_for_goal,
        counting_type, click_through_lookback_window_days, view_through_lookback_window_days,
        attribution_model, default_value, default_currency, always_use_default_value, app_id, pulled_at,
        pull_id
    FROM raw.google_ads__conversion_actions
),
newest AS (
    SELECT *
    FROM snapshots
    QUALIFY row_number() OVER (
        PARTITION BY source, account_id, conversion_action_id ORDER BY pulled_at DESC, pull_id DESC
    ) = 1
),
campaigns AS (
    SELECT source, account_id, campaign_id, selective_optimization_json
    FROM raw.google_ads__campaigns
    QUALIFY row_number() OVER (PARTITION BY source, campaign_id ORDER BY pulled_at DESC, pull_id DESC) = 1
),
optimized AS (
    SELECT
        c.source, c.account_id, c.campaign_id,
        unnest(CAST(json(c.selective_optimization_json) AS VARCHAR[])) AS conversion_action_id
    FROM campaigns AS c
    WHERE c.selective_optimization_json IS NOT NULL
),
users AS (
    SELECT
        o.source, o.account_id, o.conversion_action_id,
        list(o.campaign_id ORDER BY o.campaign_id) AS campaign_ids,
        CASE
            WHEN count(l.project_id) = count(*) AND min(l.project_id) = max(l.project_id) THEN min(l.project_id)
        END AS project_id
    FROM optimized AS o
    LEFT JOIN link.campaign_app AS l ON l.platform = o.source AND l.campaign_id = o.campaign_id
    GROUP BY o.source, o.account_id, o.conversion_action_id
)
SELECT
    n.source AS platform,
    n.account_id AS account_id,
    n.conversion_action_id AS conversion_action_id,
    n.name AS name,
    n.status AS status,
    n.type AS type,
    n.category AS category,
    n.origin AS origin,
    n.primary_for_goal AS primary_for_goal,
    n.counting_type AS counting_type,
    n.click_through_lookback_window_days AS click_through_lookback_window_days,
    n.view_through_lookback_window_days AS view_through_lookback_window_days,
    n.attribution_model AS attribution_model,
    n.default_value AS default_value,
    n.default_currency AS default_currency,
    n.always_use_default_value AS always_use_default_value,
    n.app_id AS app_ref,
    coalesce(u.campaign_ids, CAST([] AS VARCHAR[])) AS optimized_by_campaign_ids,
    u.project_id AS project_id,
    n.pulled_at AS pulled_at,
    n.pull_id AS pull_id
FROM newest AS n
LEFT JOIN users AS u
    ON u.source = n.source AND u.account_id = n.account_id AND u.conversion_action_id = n.conversion_action_id
