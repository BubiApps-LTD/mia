-- SPDX-License-Identifier: AGPL-3.0-only
-- grain: one row per ad platform campaign, its newest snapshot
-- keys: platform, campaign_id
-- Campaign entities of the four ad networks (keyed_upsert by pull time). promoted_app_ref is the key the
-- network itself reports for the promoted app (V-07); project_id comes from link.campaign_app (U-09).
WITH snapshots AS (
    SELECT source, account_id, campaign_id, campaign_name, status, promoted_app_ref, pulled_at, pull_id
    FROM raw.apple_ads__campaigns
    UNION ALL BY NAME
    SELECT source, account_id, campaign_id, campaign_name, status, promoted_app_ref, pulled_at, pull_id
    FROM raw.google_ads__campaigns
    UNION ALL BY NAME
    SELECT source, account_id, campaign_id, campaign_name, status, promoted_app_ref, pulled_at, pull_id
    FROM raw.meta_ads__campaigns
    UNION ALL BY NAME
    SELECT source, account_id, campaign_id, campaign_name, status, promoted_app_ref, pulled_at, pull_id
    FROM raw.tiktok_ads__campaigns
),
newest AS (
    SELECT source, account_id, campaign_id, campaign_name, status, promoted_app_ref, pulled_at, pull_id
    FROM snapshots
    QUALIFY row_number() OVER (PARTITION BY source, campaign_id ORDER BY pulled_at DESC, pull_id DESC) = 1
)
SELECT
    n.source AS platform,
    n.account_id AS account_id,
    n.campaign_id AS campaign_id,
    n.campaign_name AS name,
    n.status AS status,
    n.promoted_app_ref AS promoted_app_ref,
    l.project_id AS project_id,
    n.pulled_at AS pulled_at,
    n.pull_id AS pull_id
FROM newest AS n
LEFT JOIN link.campaign_app AS l ON l.platform = n.source AND l.campaign_id = n.campaign_id
