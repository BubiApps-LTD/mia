-- SPDX-License-Identifier: AGPL-3.0-only
-- grain: one row per ad platform change event and changed field, from the winning pull of its account day
-- keys: platform, account_id, change_event_id, field
-- The ad networks' own change history (V-06). Google Ads change_event (C-08): an account day is replaced in
-- full by its newest pull (an empty pull included: its window says which days it covers, V-02). actor_type
-- groups Google's client_type: ui (web, mobile app, Editor, bulk upload), api (Google Ads API, Search Ads
-- 360), automation (automated rules, scripts, applied recommendations, Google's internal tools); NULL when
-- Google names none. project_id comes from the campaign's binding (link.campaign_app, U-09); an
-- account-level change (no campaign) has none.
WITH pulls AS (
    -- every published pull of the stream; an unchanged pull reads its rows from data_pull_id (V-08)
    SELECT account_id, pull_id, data_pull_id, pulled_at, window_start, window_end
    FROM raw.published_pulls
    WHERE source = 'google_ads' AND stream = 'change_events'
),
covered AS (
    SELECT
        account_id, pull_id,
        CAST(unnest(generate_series(window_start, window_end, INTERVAL 1 DAY)) AS DATE) AS source_date
    FROM pulls
    WHERE window_start IS NOT NULL AND window_end IS NOT NULL
),
winners AS (
    -- per account day the newest pull (V-02)
    SELECT c.account_id, c.source_date, p.pull_id, p.data_pull_id, p.pulled_at
    FROM covered AS c
    JOIN pulls AS p ON p.account_id = c.account_id AND p.pull_id = c.pull_id
    QUALIFY row_number() OVER (
        PARTITION BY c.account_id, c.source_date ORDER BY p.pulled_at DESC, p.pull_id DESC
    ) = 1
),
google AS (
    SELECT
        r.source, r.account_id, r.change_event_id, r.effective_at, r.source_date, r.source_tz,
        r.client_type, r.user_email, r.resource_type, r.resource_name, r.operation, r.campaign_id,
        r.ad_group_id, r.field, r.old_value, r.new_value, w.pulled_at, w.pull_id
    FROM winners AS w
    JOIN raw.google_ads__change_events AS r
        ON r.account_id = w.account_id AND r.source_date = w.source_date AND r.pull_id = w.data_pull_id
)
SELECT
    g.source AS platform,
    g.account_id AS account_id,
    g.change_event_id AS change_event_id,
    g.effective_at AS effective_at,
    g.source_date AS source_date,
    g.source_tz AS source_tz,
    CASE
        WHEN g.client_type IN (
            'GOOGLE_ADS_WEB_CLIENT', 'GOOGLE_ADS_MOBILE_APP', 'GOOGLE_ADS_EDITOR', 'GOOGLE_ADS_BULK_UPLOAD'
        ) THEN 'ui'
        WHEN g.client_type IN ('GOOGLE_ADS_API', 'SEARCH_ADS_360_SYNC', 'SEARCH_ADS_360_POST') THEN 'api'
        WHEN g.client_type IN (
            'GOOGLE_ADS_AUTOMATED_RULE', 'GOOGLE_ADS_SCRIPTS', 'GOOGLE_ADS_RECOMMENDATIONS',
            'GOOGLE_ADS_RECOMMENDATIONS_SUBSCRIPTION', 'INTERNAL_TOOL'
        ) THEN 'automation'
    END AS actor_type,
    g.user_email AS actor,
    g.client_type AS client_type,
    lower(g.resource_type) AS entity_type,
    g.resource_name AS entity,
    g.operation AS operation,
    g.campaign_id AS campaign_id,
    g.ad_group_id AS ad_group_id,
    g.field AS field,
    g.old_value AS old_value,
    g.new_value AS new_value,
    l.project_id AS project_id,
    g.pulled_at AS pulled_at,
    g.pull_id AS pull_id
FROM google AS g
LEFT JOIN link.campaign_app AS l ON l.platform = g.source AND l.campaign_id = g.campaign_id
