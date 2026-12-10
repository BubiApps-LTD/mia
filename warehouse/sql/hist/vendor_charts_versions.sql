-- SPDX-License-Identifier: AGPL-3.0-only
-- grain: one row per provider chart, day, measure and segment, in every complete pull that held it
-- keys: provider, account_id, chart_name, source_date, measure_name, segment_dimension, segment_index, pull_id
-- Every pull version of core.vendor_charts (P7.15, V-02): the rows of every complete pull, the replacement
-- rule not applied. The model is core.vendor_charts with each winner selection replayed in pulled_at order
-- under the core precedence: valid_from is the pulled_at at which a version became the one core shows,
-- valid_to the pulled_at at which the next winner replaced it ('infinity' while current; both NULL for a
-- version that never won). The open versions are core.vendor_charts; retracted_at as in
-- mia.lake.replacement.resolve. project_id and other lookups (bindings, links) are today's, as in core.
-- Nothing is computed (U-01).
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
replayed AS (
    SELECT
        p.pulled_at AS valid_from,
        coalesce(
            lead(p.pulled_at) OVER (
                PARTITION BY c.provider, c.account_id, c.source_date ORDER BY p.pulled_at, p.pull_id
            ),
            CAST('infinity' AS TIMESTAMPTZ)
        ) AS valid_to,
        c.provider, c.account_id, c.source_date, p.pull_id, p.data_pull_id, p.pulled_at
    FROM covered AS c
    JOIN pulls AS p ON p.provider = c.provider AND p.account_id = c.account_id AND p.pull_id = c.pull_id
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
),
versioned AS (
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
        w.pull_id AS pull_id,
        w.valid_from AS valid_from,
        w.valid_to AS valid_to
    FROM replayed AS w
    JOIN reported AS r
        ON r.provider = w.provider AND r.account_id = w.account_id AND r.source_date = w.source_date
        AND r.pull_id = w.data_pull_id
    LEFT JOIN bound AS p ON p.source = r.provider AND p.account_id = r.account_id
),
keyed AS (
    -- per key (the core keys): is it still in core, and when did the last version that held it there end
    SELECT
        v.*,
        coalesce(bool_or(v.valid_to = CAST('infinity' AS TIMESTAMPTZ)) OVER (PARTITION BY 
            v.provider, v.account_id, v.chart_name, v.source_date, v.measure_name, v.segment_dimension,
            v.segment_index
        ), false)
            AS key_current,
        max(v.valid_to) OVER (PARTITION BY 
            v.provider, v.account_id, v.chart_name, v.source_date, v.measure_name, v.segment_dimension,
            v.segment_index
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
            k.provider, k.account_id, k.chart_name, k.chart_display_name, k.resolution, k.source_date,
            k.source_tz, k.cohort_at, k.measure_index, k.measure_name, k.measure_unit, k.measure_description,
            k.segment_dimension, k.segment_index, k.segment_name, k.segment_is_other, k.segment_is_total,
            k.value, k.incomplete, k.currency, k.last_computed_at, k.vendor_computed, k.project_id
        ) END AS retracted_at
    FROM keyed AS k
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
    r.value AS value,
    r.incomplete AS incomplete,
    r.currency AS currency,
    r.last_computed_at AS last_computed_at,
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
