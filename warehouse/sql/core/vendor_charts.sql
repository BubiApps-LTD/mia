-- SPDX-License-Identifier: AGPL-3.0-only
-- grain: one row per provider chart, day, measure and segment
-- keys: provider, account_id, chart_name, source_date, measure_name, segment_dimension, segment_index
-- RevenueCat Charts (C-01), the Adapty Analytics Export (C-02) and the Superwall hourly summaries (C-03)
-- as the provider computed them (D-10):
-- always vendor_computed, never merged, corrected or recomputed by MIA (U-01). Each charts/analytics pull
-- replaces the account days of its window (replace_scope by account day), so a day the provider recomputed
-- follows the newest pull. Adapty: a chart's metrics are its measures (answer order) and the points of one
-- metric and day are its segments (answer order); a point without a readable day stays in raw. Superwall:
-- sw.events_hr_agg read with FINAL and finalized by ClickHouse; chart events_hr_agg at resolution hour, each
-- value column a measure (table order), each hour and dimension set of a day a segment (by hour, then
-- dimensions); a value that is not a number stays in raw. project_id comes from the rc_project, adapty_app
-- or superwall_app binding (U-09).
-- Tenjin (C-16, P6.07): the cohort metrics of the spend report (chart spend_cohort) per install day, each
-- metric a measure (position in the asked list), each campaign and country of a day a segment (by channel,
-- campaign and country; segment_name the JSON of them), cohort_strategy RELATIVE; replace_scope by app day
-- (37 days re-read); project from the app's tenjin mmp_app binding.
WITH tenjin_reported AS (
    SELECT
        account_id, pull_id, 'spend_cohort' AS chart_name, CAST(NULL AS VARCHAR) AS chart_display_name,
        'day' AS resolution, source_date, source_tz, CAST(NULL AS TIMESTAMPTZ) AS cohort_at,
        metric_index AS measure_index, metric AS measure_name, unit AS measure_unit,
        dense_rank() OVER (
            PARTITION BY account_id, pull_id, source_date
            ORDER BY coalesce(CAST(ad_network_id AS VARCHAR), ''), coalesce(campaign_id, ''),
                coalesce(campaign_name, ''), coalesce(country, '')
        ) - 1 AS segment_index,
        to_json(struct_pack(
            ad_network_id := ad_network_id, ad_network_name := ad_network_name, campaign_id := campaign_id,
            campaign_name := campaign_name, country := country, cohort_strategy := cohort_strategy
        ))::VARCHAR AS segment_name,
        value, CAST(NULL AS BOOLEAN) AS incomplete, unit AS currency,
        CAST(NULL AS TIMESTAMPTZ) AS last_computed_at
    FROM raw.tenjin__cohort_daily
),
superwall_reported AS (
    SELECT
        account_id, pull_id, 'events_hr_agg' AS chart_name, CAST(NULL AS VARCHAR) AS chart_display_name,
        'hour' AS resolution, source_date, source_tz, hour_at AS cohort_at, measure_index,
        measure_name, CAST(NULL AS VARCHAR) AS measure_unit,
        row_number() OVER (
            PARTITION BY account_id, pull_id, measure_index, source_date ORDER BY hour_at, dimensions
        ) - 1 AS segment_index,
        dimensions AS segment_name, value, CAST(NULL AS BOOLEAN) AS incomplete,
        CAST(NULL AS VARCHAR) AS currency, CAST(NULL AS TIMESTAMPTZ) AS last_computed_at
    FROM raw.superwall__hourly_summary
    WHERE value IS NOT NULL
),
adapty_reported AS (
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
        source_date, source_tz, cohort_at, measure_index, measure_name, measure_unit, measure_description,
        segment_dimension, segment_index, segment_name, segment_is_other, segment_is_total, value, incomplete,
        -- raw repeats the chart-level yaxis_currency on every measure: only a '$' measure is money (P15.19)
        CASE WHEN measure_unit = '$' THEN currency END AS currency, last_computed_at
    FROM raw.revenuecat__charts
    UNION ALL BY NAME
    SELECT 'adapty' AS provider, * FROM adapty_reported
    UNION ALL BY NAME
    SELECT 'superwall' AS provider, * FROM superwall_reported
    UNION ALL BY NAME
    SELECT 'tenjin' AS provider, * FROM tenjin_reported
),
pulls AS (
    -- every published pull of the streams; an unchanged pull reads its rows from data_pull_id (V-08)
    SELECT source AS provider, account_id, pull_id, data_pull_id, pulled_at, window_start, window_end
    FROM raw.published_pulls
    WHERE (source = 'revenuecat' AND stream = 'charts') OR (source = 'adapty' AND stream = 'analytics')
        OR (source = 'superwall' AND stream = 'hourly_summary')
        OR (source = 'tenjin' AND stream = 'cohort_daily')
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
        OR (source = 'superwall' AND selector_type = 'superwall_app')
        OR (source = 'tenjin' AND selector_type = 'mmp_app')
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
    r.measure_description AS measure_description,
    r.segment_dimension AS segment_dimension,
    r.segment_index AS segment_index,
    r.segment_name AS segment_name,
    r.segment_is_other AS segment_is_other,
    r.segment_is_total AS segment_is_total,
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
