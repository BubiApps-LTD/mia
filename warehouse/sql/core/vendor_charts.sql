-- SPDX-License-Identifier: AGPL-3.0-only
-- grain: one row per provider chart, day, measure and segment
-- keys: provider, account_id, chart_name, source_date, measure_index, segment_index
-- RevenueCat Charts as RevenueCat computed them (C-01, D-10): always vendor_computed, never merged,
-- corrected or recomputed by MIA (U-01). Each charts pull replaces the project days of its window
-- (replace_scope by account day), so a day RevenueCat recomputed follows the newest pull. project_id comes
-- from the rc_project binding (U-09).
WITH reported AS (
    SELECT * FROM raw.revenuecat__charts
),
pulls AS (
    -- every published pull of the stream; an unchanged pull reads its rows from data_pull_id (V-08)
    SELECT account_id, pull_id, data_pull_id, pulled_at, window_start, window_end
    FROM raw.published_pulls
    WHERE source = 'revenuecat' AND stream = 'charts'
),
covered AS (
    -- the account days a pull replaces: every day of its window, rows or not, and every day it holds rows for
    SELECT
        account_id, pull_id,
        CAST(unnest(generate_series(window_start, window_end, INTERVAL 1 DAY)) AS DATE) AS source_date
    FROM pulls
    WHERE window_start IS NOT NULL AND window_end IS NOT NULL
    UNION
    SELECT DISTINCT p.account_id, p.pull_id, r.source_date
    FROM pulls AS p
    JOIN reported AS r ON r.account_id = p.account_id AND r.pull_id = p.data_pull_id
),
winners AS (
    SELECT c.account_id, c.source_date, p.pull_id, p.data_pull_id, p.pulled_at
    FROM covered AS c
    JOIN pulls AS p ON p.account_id = c.account_id AND p.pull_id = c.pull_id
    QUALIFY row_number() OVER (
        PARTITION BY c.account_id, c.source_date ORDER BY p.pulled_at DESC, p.pull_id DESC
    ) = 1
),
rc_projects AS (
    SELECT
        source,
        selector_value AS account_id,
        CASE WHEN min(project_id) = max(project_id) THEN min(project_id) END AS project_id
    FROM core.project_bindings
    WHERE selector_type = 'rc_project'
    GROUP BY source, selector_value
)
SELECT
    'revenuecat' AS provider,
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
    ON r.account_id = w.account_id AND r.source_date = w.source_date AND r.pull_id = w.data_pull_id
LEFT JOIN rc_projects AS p ON p.source = 'revenuecat' AND p.account_id = r.account_id
