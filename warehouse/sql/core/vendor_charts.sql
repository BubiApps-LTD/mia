-- SPDX-License-Identifier: AGPL-3.0-only
-- grain: one row per provider chart, day, measure and segment
-- keys: provider, account_id, chart_name, source_date, measure_index, segment_index
-- RevenueCat Charts (C-01) and the Adapty Analytics Export (C-02) as the provider computed them (D-10):
-- always vendor_computed, never merged, corrected or recomputed by MIA (U-01). Each charts/analytics pull
-- replaces the account days of its window (replace_scope by account day), so a day the provider recomputed
-- follows the newest pull. Adapty: a chart's metrics are its measures (answer order) and the points of one
-- metric and day are its segments (answer order); a point without a readable day stays in raw. project_id
-- comes from the rc_project or adapty_app binding (U-09).
WITH adapty_reported AS (
    SELECT
        account_id, pull_id, chart_id AS chart_name, CAST(NULL AS VARCHAR) AS chart_display_name,
        'day' AS resolution, source_date, source_tz, CAST(NULL AS TIMESTAMPTZ) AS cohort_at,
        metric_index AS measure_index, coalesce(metric_name, metric_key) AS measure_name,
        unit AS measure_unit,
        row_number() OVER (
            PARTITION BY account_id, pull_id, chart_id, metric_index, source_date ORDER BY item_index
        ) - 1 AS segment_index,
        segment AS segment_name, value, CAST(NULL AS BOOLEAN) AS incomplete,
        CASE WHEN regexp_full_match(coalesce(unit, ''), '[A-Z]{3}') THEN unit END AS currency,
        CAST(NULL AS TIMESTAMPTZ) AS last_computed_at
    FROM raw.adapty__analytics
    WHERE source_date IS NOT NULL
),
reported AS (
    SELECT
        'revenuecat' AS provider, account_id, pull_id, chart_name, chart_display_name, resolution,
        source_date, source_tz, cohort_at, measure_index, measure_name, measure_unit, segment_index,
        segment_name, value, incomplete, currency, last_computed_at
    FROM raw.revenuecat__charts
    UNION ALL BY NAME
    SELECT 'adapty' AS provider, * FROM adapty_reported
),
pulls AS (
    -- every published pull of the streams; an unchanged pull reads its rows from data_pull_id (V-08)
    SELECT source AS provider, account_id, pull_id, data_pull_id, pulled_at, window_start, window_end
    FROM raw.published_pulls
    WHERE (source = 'revenuecat' AND stream = 'charts') OR (source = 'adapty' AND stream = 'analytics')
),
covered AS (
    -- the account days a pull replaces: every day of its window, rows or not, and every day it holds rows for
    SELECT
        provider, account_id, pull_id,
        CAST(unnest(generate_series(window_start, window_end, INTERVAL 1 DAY)) AS DATE) AS source_date
    FROM pulls
    WHERE window_start IS NOT NULL AND window_end IS NOT NULL
    UNION
    SELECT DISTINCT p.provider, p.account_id, p.pull_id, r.source_date
    FROM pulls AS p
    JOIN reported AS r ON r.provider = p.provider AND r.account_id = p.account_id AND r.pull_id = p.data_pull_id
),
winners AS (
    SELECT c.provider, c.account_id, c.source_date, p.pull_id, p.data_pull_id, p.pulled_at
    FROM covered AS c
    JOIN pulls AS p ON p.provider = c.provider AND p.account_id = c.account_id AND p.pull_id = c.pull_id
    QUALIFY row_number() OVER (
        PARTITION BY c.provider, c.account_id, c.source_date ORDER BY p.pulled_at DESC, p.pull_id DESC
    ) = 1
),
bound AS (
    SELECT
        source,
        selector_value AS account_id,
        CASE WHEN min(project_id) = max(project_id) THEN min(project_id) END AS project_id
    FROM core.project_bindings
    WHERE (source = 'revenuecat' AND selector_type = 'rc_project')
        OR (source = 'adapty' AND selector_type = 'adapty_app')
    GROUP BY source, selector_value
)
SELECT
    r.provider AS provider,
    r.account_id AS account_id,
    r.chart_name AS chart_name,
    r.chart_display_name AS chart_display_name,
    r.resolution AS resolution,
    r.source_date AS source_date,
    r.source_tz AS source_tz,
    r.cohort_at AS cohort_at,
    r.measure_index AS measure_index,
    r.measure_name AS measure_name,
    r.measure_unit AS measure_unit,
    r.segment_index AS segment_index,
    r.segment_name AS segment_name,
    CAST(r.value AS DECIMAL(38, 9)) AS value,
    r.incomplete AS incomplete,
    r.currency AS currency,
    r.last_computed_at AS last_computed_at,
    true AS vendor_computed,
    p.project_id AS project_id,
    w.pulled_at AS pulled_at,
    w.pull_id AS pull_id
FROM winners AS w
JOIN reported AS r
    ON r.provider = w.provider AND r.account_id = w.account_id AND r.source_date = w.source_date
    AND r.pull_id = w.data_pull_id
LEFT JOIN bound AS p ON p.source = r.provider AND p.account_id = r.account_id
