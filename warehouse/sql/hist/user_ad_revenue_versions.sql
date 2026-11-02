-- SPDX-License-Identifier: AGPL-3.0-only
-- grain: one row per ad revenue source account, UTC day, app, ad unit, placement and user as the source reports it, in every complete pull that held it
-- keys: source, account_id, source_date, app_id, platform, ad_unit_id, placement, advertising_id, idfv, user_id, pull_id
-- partition: source_date
-- Every pull version of core.user_ad_revenue (P7.15, V-02): the rows of every complete pull, the replacement
-- rule not applied. The model is core.user_ad_revenue with each winner selection replayed in pulled_at order
-- under the core precedence: valid_from is the pulled_at at which a version became the one core shows,
-- valid_to the pulled_at at which the next winner replaced it ('infinity' while current; both NULL for a
-- version that never won). The open versions are core.user_ad_revenue; retracted_at as in
-- mia.lake.replacement.resolve. project_id and other lookups (bindings, links) are today's, as in core.
-- Nothing is computed (U-01).
WITH pulls AS (
    -- every published user-level pull; an unchanged pull reads its rows from data_pull_id (V-08)
    SELECT stream, account_id, pull_id, data_pull_id, pulled_at, window_start, window_end
    FROM raw.published_pulls
    WHERE source = 'applovin_max' AND stream = 'user_revenue_daily'
),
covered AS (
    SELECT
        stream, account_id, pull_id, data_pull_id, pulled_at,
        CAST(unnest(generate_series(window_start, window_end, INTERVAL 1 DAY)) AS DATE) AS source_date
    FROM pulls
    WHERE window_start IS NOT NULL AND window_end IS NOT NULL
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
winning AS (
    SELECT r.*, w.pulled_at AS won_at, w.pull_id AS won_pull_id, w.valid_from, w.valid_to
    FROM replayed AS w
    JOIN raw.applovin_max__user_revenue_daily AS r
        ON r.stream = w.stream AND r.account_id = w.account_id AND r.pull_id = w.data_pull_id
        AND r.source_date = w.source_date
),
unit_bindings AS (
    SELECT
        selector_value AS ad_unit_id,
        project_id,
        CASE WHEN method = 'manual' THEN 0 ELSE 1 END AS method_rank
    FROM core.project_bindings
    WHERE source = 'applovin_max' AND selector_type = 'ad_unit'
),
unit_projects AS (
    SELECT
        ad_unit_id,
        CASE WHEN min(project_id) = max(project_id) THEN min(project_id) END AS project_id
    FROM (
        SELECT ad_unit_id, project_id
        FROM unit_bindings
        QUALIFY method_rank = min(method_rank) OVER (PARTITION BY ad_unit_id)
    )
    GROUP BY ad_unit_id
),
versioned AS (
    SELECT
        r.source AS source,
        r.account_id AS account_id,
        r.source_date AS source_date,
        r.source_tz AS source_tz,
        r.package_name AS app_id,
        lower(r.platform) AS platform,
        r.ad_unit_id AS ad_unit_id,
        r.placement AS placement,
        r.idfa AS advertising_id,
        r.idfv AS idfv,
        r.user_id AS user_id,
        r.impressions AS impressions,
        CAST(r.revenue AS DECIMAL(38, 9)) AS revenue,
        r.currency AS currency,
        p.project_id AS project_id,
        r.won_at AS pulled_at,
        r.won_pull_id AS pull_id,
        r.valid_from AS valid_from,
        r.valid_to AS valid_to
    FROM winning AS r
    LEFT JOIN unit_projects AS p ON p.ad_unit_id = r.ad_unit_id
),
keyed AS (
    -- per key (the core keys): is it still in core, and when did the last version that held it there end
    SELECT
        v.*,
        coalesce(bool_or(v.valid_to = CAST('infinity' AS TIMESTAMPTZ)) OVER (PARTITION BY 
            v.source, v.account_id, v.source_date, v.app_id, v.platform, v.ad_unit_id, v.placement,
            v.advertising_id, v.idfv, v.user_id
        ), false)
            AS key_current,
        max(v.valid_to) OVER (PARTITION BY 
            v.source, v.account_id, v.source_date, v.app_id, v.platform, v.ad_unit_id, v.placement,
            v.advertising_id, v.idfv, v.user_id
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
            k.source, k.account_id, k.source_date, k.source_tz, k.app_id, k.platform, k.ad_unit_id,
            k.placement, k.advertising_id, k.idfv, k.user_id, k.impressions, k.revenue, k.currency,
            k.project_id
        ) END AS retracted_at
    FROM keyed AS k
)
SELECT
    r.source AS source,
    r.account_id AS account_id,
    r.source_date AS source_date,
    r.source_tz AS source_tz,
    r.app_id AS app_id,
    r.platform AS platform,
    r.ad_unit_id AS ad_unit_id,
    r.placement AS placement,
    r.advertising_id AS advertising_id,
    r.idfv AS idfv,
    r.user_id AS user_id,
    r.impressions AS impressions,
    r.revenue AS revenue,
    r.currency AS currency,
    r.project_id AS project_id,
    r.pulled_at AS pulled_at,
    r.pull_id AS pull_id,
    r.valid_from AS valid_from,
    r.valid_to AS valid_to,
    r.retracted_at AS retracted_at
FROM retracted AS r
-- stored by (valid_to, source_date) so zone maps skip superseded versions for a recent as_of (ADR-0026)
ORDER BY valid_to, source_date
