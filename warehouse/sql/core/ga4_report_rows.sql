-- SPDX-License-Identifier: AGPL-3.0-only
-- grain: one row per GA4 property, report definition, day, cohort day offset, dimension combination and metric
-- keys: property_id, report_def_id, range_start, range_end, source_date, cohort_nth_day, dimensions, metric
-- partition: source_date
-- GA4 Data API reports (C-06, P5.01) of the default report definitions (meta.ga4_report_defs), one stream
-- each, and the agent-defined reports and funnels of source_query_ga4 (P5.02, stream agent_reports).
-- Values are GA4's own aggregates (vendor_computed), never recomputed (U-01). replace_scope (V-02): a
-- property day of a default report is replaced in full by the newest pull whose window covers it, also when
-- that pull has no row for the day; an agent definition's answer for one range is replaced in full by the
-- newest pull of that definition and range (the pull's account is <property>:<report_def_id>). GA4's
-- thresholding, sampling and (other) flags stay on every row (V-05). project_id comes from the
-- ga4_property binding of the property (U-09).
WITH pulls AS (
    -- every published report pull; an unchanged pull reads its rows from data_pull_id (V-08)
    SELECT stream, account_id, pull_id, data_pull_id, pulled_at, window_start, window_end
    FROM raw.published_pulls
    WHERE source = 'ga4'
        AND stream IN ('events_daily', 'geo_daily', 'acquisition_daily', 'google_ads_daily', 'cohort_daily')
),
covered AS (
    SELECT
        stream, account_id, pull_id, data_pull_id, pulled_at,
        CAST(unnest(generate_series(window_start, window_end, INTERVAL 1 DAY)) AS DATE) AS source_date
    FROM pulls
    WHERE window_start IS NOT NULL AND window_end IS NOT NULL
),
agent_winners AS (
    -- one definition and range per agent pull account and window: the newest pull answers it
    SELECT account_id, pull_id, data_pull_id, pulled_at
    FROM raw.published_pulls
    WHERE source = 'ga4' AND stream = 'agent_reports'
    QUALIFY row_number() OVER (
        PARTITION BY account_id, window_start, window_end ORDER BY pulled_at DESC, pull_id DESC
    ) = 1
),
winners AS (
    SELECT *
    FROM covered
    QUALIFY row_number() OVER (
        PARTITION BY stream, account_id, source_date ORDER BY pulled_at DESC, pull_id DESC
    ) = 1
),
report_rows AS (
    SELECT * FROM raw.ga4__events_daily
    UNION ALL BY NAME
    SELECT * FROM raw.ga4__geo_daily
    UNION ALL BY NAME
    SELECT * FROM raw.ga4__acquisition_daily
    UNION ALL BY NAME
    SELECT * FROM raw.ga4__google_ads_daily
    UNION ALL BY NAME
    SELECT * FROM raw.ga4__cohort_daily
),
all_rows AS (
    SELECT r.*, CAST(NULL AS DATE) AS range_start, CAST(NULL AS DATE) AS range_end, w.pulled_at AS won_at,
        w.pull_id AS won_pull_id
    FROM winners AS w
    JOIN report_rows AS r
        ON r.stream = w.stream AND r.account_id = w.account_id AND r.pull_id = w.data_pull_id
        AND r.source_date = w.source_date
    UNION ALL BY NAME
    SELECT r.*, w.pulled_at AS won_at, w.pull_id AS won_pull_id
    FROM agent_winners AS w
    JOIN raw.ga4__agent_reports AS r ON r.account_id = w.account_id AND r.pull_id = w.data_pull_id
),
property_projects AS (
    SELECT
        selector_value AS property_id,
        CASE WHEN min(project_id) = max(project_id) THEN min(project_id) END AS project_id
    FROM core.project_bindings
    WHERE source = 'ga4' AND selector_type = 'ga4_property'
    GROUP BY selector_value
)
SELECT
    r.property_id AS property_id,
    r.report_def_id AS report_def_id,
    r.range_start AS range_start,
    r.range_end AS range_end,
    r.source_date AS source_date,
    r.source_tz AS source_tz,
    r.cohort_nth_day AS cohort_nth_day,
    r.dimensions_json AS dimensions,
    r.metric AS metric,
    r.metric_type AS metric_type,
    CAST(r.value AS DECIMAL(38, 9)) AS value,
    r.currency AS currency,
    r.thresholded AS thresholded,
    r.sampled AS sampled,
    r.samples_read_count AS samples_read_count,
    r.sampling_space_size AS sampling_space_size,
    r.other_row_loss AS other_row_loss,
    r.other_row AS other_row,
    true AS vendor_computed,
    p.project_id AS project_id,
    r.won_at AS pulled_at,
    r.won_pull_id AS pull_id
FROM all_rows AS r
LEFT JOIN property_projects AS p ON p.property_id = r.property_id
