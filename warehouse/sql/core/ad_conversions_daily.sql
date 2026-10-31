-- SPDX-License-Identifier: AGPL-3.0-only
-- grain: one row per ad platform campaign, source day, measurement product and action type
-- keys: platform, campaign_id, source_date, measurement_product, action_type
-- partition: source_date
-- Conversion claims by measurement product (replace_scope by account day). Products describe the same
-- conversions in different ways and overlap; they are never added to each other. Google Ads (C-08) reports
-- per conversion action (action_type = the conversion action id) with its Conversions and All conversions
-- columns as two products; its counts may be fractional, so value_count is a decimal for every network.
-- Meta Ads (C-09) reports per action type with one product per attribution window (1d_click, 7d_click,
-- 28d_click, 1d_ev, 1d_view) and default (the ad account's own setting); value_count is NULL where Meta
-- reports only a value.
WITH reported AS (
    SELECT
        source, account_id, campaign_id, source_date, source_tz, measurement_product, action_type,
        action_name, action_category, value_count, value_amount, currency, source_revision, pulled_at, pull_id
    FROM raw.google_ads__conversions_daily
    UNION ALL BY NAME
    SELECT
        source, account_id, campaign_id, source_date, source_tz, measurement_product, action_type,
        value_count, value_amount, currency, source_revision, pulled_at, pull_id
    FROM raw.meta_ads__conversions_daily
),
pulls AS (
    -- every published pull of the stream; an unchanged pull reads its rows from data_pull_id (V-08)
    SELECT source, account_id, pull_id, data_pull_id, pulled_at, source_revision, window_start, window_end
    FROM raw.published_pulls
    WHERE stream = 'conversions_daily' AND source IN ('google_ads', 'meta_ads')
),
row_days AS (
    SELECT source, account_id, pull_id AS data_pull_id, source_date, max(source_revision) AS row_revision
    FROM reported
    GROUP BY source, account_id, pull_id, source_date
),
covered AS (
    -- the account days a pull replaces: every day of its window, rows or not (an empty scope), and every
    -- day it holds rows for
    SELECT
        source, account_id, pull_id,
        CAST(unnest(generate_series(window_start, window_end, INTERVAL 1 DAY)) AS DATE) AS source_date
    FROM pulls
    WHERE window_start IS NOT NULL AND window_end IS NOT NULL
    UNION
    SELECT p.source, p.account_id, p.pull_id, d.source_date
    FROM pulls AS p
    JOIN row_days AS d
        ON d.source = p.source AND d.account_id = p.account_id AND d.data_pull_id = p.data_pull_id
),
winners AS (
    -- per account day the pull of the newest source revision, then the newest pull (V-02)
    SELECT
        c.source, c.account_id, c.source_date, p.pull_id, p.data_pull_id, p.pulled_at,
        coalesce(p.source_revision, d.row_revision) AS source_revision
    FROM covered AS c
    JOIN pulls AS p ON p.source = c.source AND p.account_id = c.account_id AND p.pull_id = c.pull_id
    LEFT JOIN row_days AS d
        ON d.source = p.source AND d.account_id = p.account_id AND d.data_pull_id = p.data_pull_id
        AND d.source_date = c.source_date
    QUALIFY row_number() OVER (
        PARTITION BY c.source, c.account_id, c.source_date
        ORDER BY coalesce(p.source_revision, d.row_revision) DESC NULLS LAST, p.pulled_at DESC, p.pull_id DESC
    ) = 1
),
winning AS (
    SELECT
        r.source, r.account_id, r.campaign_id, r.source_date, r.source_tz, r.measurement_product,
        r.action_type, r.action_name, r.action_category, r.value_count, r.value_amount, r.currency,
        w.source_revision, w.pulled_at, w.pull_id
    FROM winners AS w
    JOIN reported AS r
        ON r.source = w.source AND r.account_id = w.account_id AND r.source_date = w.source_date
        AND r.pull_id = w.data_pull_id
)
SELECT
    w.source AS platform,
    w.account_id AS account_id,
    w.campaign_id AS campaign_id,
    w.source_date AS source_date,
    w.source_tz AS source_tz,
    w.measurement_product AS measurement_product,
    w.action_type AS action_type,
    w.action_name AS action_name,
    w.action_category AS action_category,
    CAST(w.value_count AS DECIMAL(38, 9)) AS value_count,
    CAST(w.value_amount AS DECIMAL(38, 9)) AS value_amount,
    w.currency AS currency,
    l.project_id AS project_id,
    w.source_revision AS source_revision,
    w.pulled_at AS pulled_at,
    w.pull_id AS pull_id
FROM winning AS w
LEFT JOIN link.campaign_app AS l ON l.platform = w.source AND l.campaign_id = w.campaign_id
