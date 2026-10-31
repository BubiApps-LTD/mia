-- SPDX-License-Identifier: AGPL-3.0-only
-- grain: one row per store app, source day, metric set, dimension combination and metric
-- keys: source, account_id, store_app_ref, source_date, metric_set, dimensions, metric
-- partition: source_date
-- App vitals exactly as the store computed them (C-05 Google Play Developer Reporting API: crash rate, ANR
-- rate, slow start rate and their distinct users per America/Los_Angeles day). The values are the store's
-- own computations (vendor_computed); MIA computes no rate (U-01). Per app, metric set and day the newest
-- pull that has rows for it wins and replaces the day (V-02); a pull without rows for a day replaces
-- nothing. project_id comes from the store_app binding of the app (U-09).
WITH pulls AS (
    -- every published vitals pull; an unchanged pull reads its rows from data_pull_id (V-08)
    SELECT account_id, pull_id, data_pull_id, pulled_at
    FROM raw.published_pulls
    WHERE source = 'google_play' AND stream = 'vitals_daily'
),
covered AS (
    SELECT DISTINCT
        p.account_id, p.pull_id, p.data_pull_id, p.pulled_at, v.package_name, v.metric_set, v.source_date
    FROM pulls AS p
    JOIN raw.google_play__vitals_daily AS v ON v.account_id = p.account_id AND v.pull_id = p.data_pull_id
),
winners AS (
    SELECT *
    FROM covered
    QUALIFY row_number() OVER (
        PARTITION BY account_id, package_name, metric_set, source_date ORDER BY pulled_at DESC, pull_id DESC
    ) = 1
),
app_projects AS (
    SELECT
        source,
        selector_value AS app_ref,
        CASE WHEN min(project_id) = max(project_id) THEN min(project_id) END AS project_id
    FROM core.project_bindings
    WHERE selector_type = 'store_app'
    GROUP BY source, selector_value
)
SELECT
    'google_play' AS source,
    v.account_id AS account_id,
    v.package_name AS store_app_ref,
    v.source_date AS source_date,
    v.source_tz AS source_tz,
    v.aggregation_period AS aggregation_period,
    v.metric_set AS metric_set,
    v.dimensions_json AS dimensions,
    v.metric AS metric,
    CAST(v.value AS DECIMAL(38, 9)) AS value,
    true AS vendor_computed,
    p.project_id AS project_id,
    w.pulled_at AS pulled_at,
    w.pull_id AS pull_id
FROM winners AS w
JOIN raw.google_play__vitals_daily AS v
    ON v.account_id = w.account_id AND v.pull_id = w.data_pull_id AND v.package_name = w.package_name
    AND v.metric_set = w.metric_set AND v.source_date = w.source_date
LEFT JOIN app_projects AS p ON p.source = 'google_play' AND p.app_ref = v.package_name
