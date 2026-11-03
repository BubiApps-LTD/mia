-- SPDX-License-Identifier: AGPL-3.0-only
-- grain: one row per GA4 property, report definition, day, cohort day offset, dimension combination and metric, in every complete pull that held it
-- keys: property_id, report_def_id, range_start, range_end, source_date, cohort_nth_day, dimensions, metric, pull_id
-- partition: source_date
-- Every pull version of core.ga4_report_rows (P7.15, V-02): the rows of every complete pull, the replacement
-- rule not applied. The model is core.ga4_report_rows with each winner selection replayed in pulled_at order
-- under the core precedence: valid_from is the pulled_at at which a version became the one core shows,
-- valid_to the pulled_at at which the next winner replaced it ('infinity' while current; both NULL for a
-- version that never won). The open versions are core.ga4_report_rows; retracted_at as in
-- mia.lake.replacement.resolve. project_id and other lookups (bindings, links) are today's, as in core.
-- Nothing is computed (U-01).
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
agent_replayed AS (
    -- one definition and range per agent pull account and window: the newest pull answers it
    SELECT
        pulled_at AS valid_from,
        coalesce(
            lead(pulled_at) OVER (
                PARTITION BY account_id, window_start, window_end ORDER BY pulled_at, pull_id
            ),
            CAST('infinity' AS TIMESTAMPTZ)
        ) AS valid_to,
        account_id, pull_id, data_pull_id, pulled_at
    FROM raw.published_pulls
    WHERE source = 'ga4' AND stream = 'agent_reports'
),
replayed AS (
    SELECT
        pulled_at AS valid_from,
        coalesce(
            lead(pulled_at) OVER (PARTITION BY stream, account_id, source_date ORDER BY pulled_at, pull_id),
            CAST('infinity' AS TIMESTAMPTZ)
        ) AS valid_to,
        *
    FROM covered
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
        w.pull_id AS won_pull_id, w.valid_from, w.valid_to
    FROM replayed AS w
    JOIN report_rows AS r
        ON r.stream = w.stream AND r.account_id = w.account_id AND r.pull_id = w.data_pull_id
        AND r.source_date = w.source_date
    UNION ALL BY NAME
    SELECT r.*, w.pulled_at AS won_at, w.pull_id AS won_pull_id, w.valid_from, w.valid_to
    FROM agent_replayed AS w
    JOIN raw.ga4__agent_reports AS r ON r.account_id = w.account_id AND r.pull_id = w.data_pull_id
),
property_projects AS (
    SELECT
        selector_value AS property_id,
        CASE WHEN min(project_id) = max(project_id) THEN min(project_id) END AS project_id
    FROM core.project_bindings
    WHERE source = 'ga4' AND selector_type = 'ga4_property'
    GROUP BY selector_value
),
versioned AS (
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
        r.won_pull_id AS pull_id,
        r.valid_from AS valid_from,
        r.valid_to AS valid_to
    FROM all_rows AS r
    LEFT JOIN property_projects AS p ON p.property_id = r.property_id
),
keyed AS (
    -- per key (the core keys): is it still in core, and when did the last version that held it there end
    SELECT
        v.*,
        coalesce(bool_or(v.valid_to = CAST('infinity' AS TIMESTAMPTZ)) OVER (PARTITION BY 
            v.property_id, v.report_def_id, v.range_start, v.range_end, v.source_date, v.cohort_nth_day,
            v.dimensions, v.metric
        ), false)
            AS key_current,
        max(v.valid_to) OVER (PARTITION BY 
            v.property_id, v.report_def_id, v.range_start, v.range_end, v.source_date, v.cohort_nth_day,
            v.dimensions, v.metric
        ) AS key_left_core_at
    FROM versioned AS v
),
retracted AS (
    -- a key no longer in core: absent since the end of its last version in core, never before the row's own
    -- pull; identical rows of several pulls share the earliest such instant (mia.lake.replacement.resolve)
    SELECT
        k.*,
        CASE WHEN NOT k.key_current THEN min(
            greatest(coalesce(k.key_left_core_at, k.pulled_at), k.pulled_at)
        ) OVER (
            PARTITION BY
            k.property_id, k.report_def_id, k.range_start, k.range_end, k.source_date, k.source_tz,
            k.cohort_nth_day, k.dimensions, k.metric, k.metric_type, k.value, k.currency, k.thresholded,
            k.sampled, k.samples_read_count, k.sampling_space_size, k.other_row_loss, k.other_row,
            k.vendor_computed, k.project_id
        ) END AS retracted_at
    FROM keyed AS k
)
SELECT
    r.property_id AS property_id,
    r.report_def_id AS report_def_id,
    r.range_start AS range_start,
    r.range_end AS range_end,
    r.source_date AS source_date,
    r.source_tz AS source_tz,
    r.cohort_nth_day AS cohort_nth_day,
    r.dimensions AS dimensions,
    r.metric AS metric,
    r.metric_type AS metric_type,
    r.value AS value,
    r.currency AS currency,
    r.thresholded AS thresholded,
    r.sampled AS sampled,
    r.samples_read_count AS samples_read_count,
    r.sampling_space_size AS sampling_space_size,
    r.other_row_loss AS other_row_loss,
    r.other_row AS other_row,
    r.vendor_computed AS vendor_computed,
    r.project_id AS project_id,
    r.pulled_at AS pulled_at,
    r.pull_id AS pull_id,
    r.valid_from AS valid_from,
    r.valid_to AS valid_to,
    r.retracted_at AS retracted_at
FROM retracted AS r
-- stored by (valid_to, source_date) so zone maps skip superseded versions for a recent as_of (ADR-0026)
ORDER BY valid_to, source_date
