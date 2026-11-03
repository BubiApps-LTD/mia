-- SPDX-License-Identifier: AGPL-3.0-only
-- grain: one row per store app, source day, metric set, dimension combination and metric, in every complete pull that held it
-- keys: source, account_id, store_app_ref, source_date, metric_set, dimensions, metric, pull_id
-- partition: source_date
-- Every pull version of core.store_vitals_daily (P7.15, V-02): the rows of every complete pull, the
-- replacement rule not applied. The model is core.store_vitals_daily with each winner selection replayed in
-- pulled_at order under the core precedence: valid_from is the pulled_at at which a version became the one
-- core shows, valid_to the pulled_at at which the next winner replaced it ('infinity' while current; both
-- NULL for a version that never won). The open versions are core.store_vitals_daily; retracted_at as in
-- mia.lake.replacement.resolve. project_id and other lookups (bindings, links) are today's, as in core.
-- Nothing is computed (U-01).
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
replayed AS (
    SELECT
        pulled_at AS valid_from,
        coalesce(
            lead(pulled_at) OVER (
                PARTITION BY account_id, package_name, metric_set, source_date ORDER BY pulled_at, pull_id
            ),
            CAST('infinity' AS TIMESTAMPTZ)
        ) AS valid_to,
        *
    FROM covered
),
app_projects AS (
    SELECT
        source,
        selector_value AS app_ref,
        CASE WHEN min(project_id) = max(project_id) THEN min(project_id) END AS project_id
    FROM core.project_bindings
    WHERE selector_type = 'store_app'
    GROUP BY source, selector_value
),
versioned AS (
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
        w.pull_id AS pull_id,
        w.valid_from AS valid_from,
        w.valid_to AS valid_to
    FROM replayed AS w
    JOIN raw.google_play__vitals_daily AS v
        ON v.account_id = w.account_id AND v.pull_id = w.data_pull_id AND v.package_name = w.package_name
        AND v.metric_set = w.metric_set AND v.source_date = w.source_date
    LEFT JOIN app_projects AS p ON p.source = 'google_play' AND p.app_ref = v.package_name
),
keyed AS (
    -- per key (the core keys): is it still in core, and when did the last version that held it there end
    SELECT
        v.*,
        coalesce(bool_or(v.valid_to = CAST('infinity' AS TIMESTAMPTZ)) OVER (PARTITION BY 
            v.source, v.account_id, v.store_app_ref, v.source_date, v.metric_set, v.dimensions, v.metric
        ), false)
            AS key_current,
        max(v.valid_to) OVER (PARTITION BY 
            v.source, v.account_id, v.store_app_ref, v.source_date, v.metric_set, v.dimensions, v.metric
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
            k.source, k.account_id, k.store_app_ref, k.source_date, k.source_tz, k.aggregation_period,
            k.metric_set, k.dimensions, k.metric, k.value, k.vendor_computed, k.project_id
        ) END AS retracted_at
    FROM keyed AS k
)
SELECT
    r.source AS source,
    r.account_id AS account_id,
    r.store_app_ref AS store_app_ref,
    r.source_date AS source_date,
    r.source_tz AS source_tz,
    r.aggregation_period AS aggregation_period,
    r.metric_set AS metric_set,
    r.dimensions AS dimensions,
    r.metric AS metric,
    r.value AS value,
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
