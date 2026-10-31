-- SPDX-License-Identifier: AGPL-3.0-only
-- grain: one row per Google Ads ad group, asset, field type and source day, from the winning pull of its account day
-- keys: account_id, ad_group_id, asset_id, field_type, source_date
-- partition: source_date
-- ad_group_ad_asset_view of App campaigns (C-08) as Google reports it: an account day is replaced in full by
-- its newest pull (an empty pull included: its window says which days it covers, V-02). performance_label is
-- Google's own label (vendor_computed). Cost stays in the account currency (V-04). project_id comes from the
-- campaign's binding (link.campaign_app, U-09).
WITH pulls AS (
    -- every published pull of the stream; an unchanged pull reads its rows from data_pull_id (V-08)
    SELECT account_id, pull_id, data_pull_id, pulled_at, window_start, window_end
    FROM raw.published_pulls
    WHERE source = 'google_ads' AND stream = 'asset_perf_daily'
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
winning AS (
    SELECT
        r.account_id, r.campaign_id, r.ad_group_id, r.asset_id, r.asset_type, r.asset_name, r.field_type,
        r.performance_label, r.enabled, r.source_date, r.source_tz, r.impressions, r.clicks, r.spend,
        r.currency, r.conversions, r.conversions_value, w.pulled_at, w.pull_id
    FROM winners AS w
    JOIN raw.google_ads__asset_perf_daily AS r
        ON r.account_id = w.account_id AND r.source_date = w.source_date AND r.pull_id = w.data_pull_id
)
SELECT
    w.account_id AS account_id,
    w.campaign_id AS campaign_id,
    w.ad_group_id AS ad_group_id,
    w.asset_id AS asset_id,
    w.asset_type AS asset_type,
    w.asset_name AS asset_name,
    w.field_type AS field_type,
    w.source_date AS source_date,
    w.source_tz AS source_tz,
    w.performance_label AS performance_label,
    w.enabled AS enabled,
    w.impressions AS impressions,
    w.clicks AS clicks,
    w.spend AS spend,
    w.currency AS currency,
    w.conversions AS conversions,
    w.conversions_value AS conversions_value,
    TRUE AS vendor_computed,
    l.project_id AS project_id,
    w.pulled_at AS pulled_at,
    w.pull_id AS pull_id
FROM winning AS w
LEFT JOIN link.campaign_app AS l ON l.platform = 'google_ads' AND l.campaign_id = w.campaign_id
