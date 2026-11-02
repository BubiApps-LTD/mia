-- SPDX-License-Identifier: AGPL-3.0-only
-- grain: one row per ad revenue source report, account day, app, ad unit, ad source, country, format and platform, in every complete pull that held it
-- keys: source, account_id, report, source_date, app_id, ad_unit_id, network_id, country, ad_format, platform, pull_id
-- partition: source_date
-- Every pull version of core.ad_revenue_daily (P7.15, V-02): the rows of every complete pull, the replacement
-- rule not applied. The model is core.ad_revenue_daily with each winner selection replayed in pulled_at order
-- under the core precedence: valid_from is the pulled_at at which a version became the one core shows,
-- valid_to the pulled_at at which the next winner replaced it ('infinity' while current; both NULL for a
-- version that never won). The open versions are core.ad_revenue_daily; retracted_at as in
-- mia.lake.replacement.resolve. project_id and other lookups (bindings, links) are today's, as in core.
-- Nothing is computed (U-01).
WITH pulls AS (
    -- every published report pull; an unchanged pull reads its rows from data_pull_id (V-08)
    SELECT source, stream, account_id, pull_id, data_pull_id, pulled_at, window_start, window_end
    FROM raw.published_pulls
    WHERE (source = 'admob' AND stream IN ('network_daily', 'mediation_daily'))
        OR (source = 'applovin_max' AND stream = 'revenue_daily')
        OR (source = 'tenjin' AND stream = 'ad_revenue_daily')
),
covered AS (
    SELECT
        source, stream, account_id, pull_id, data_pull_id, pulled_at,
        CAST(unnest(generate_series(window_start, window_end, INTERVAL 1 DAY)) AS DATE) AS source_date
    FROM pulls
    WHERE window_start IS NOT NULL AND window_end IS NOT NULL
),
replayed AS (
    SELECT
        pulled_at AS valid_from,
        coalesce(
            lead(pulled_at) OVER (
                PARTITION BY source, stream, account_id, source_date ORDER BY pulled_at, pull_id
            ),
            CAST('infinity' AS TIMESTAMPTZ)
        ) AS valid_to,
        *
    FROM covered
),
admob_rows AS (
    SELECT * FROM raw.admob__network_daily
    UNION ALL BY NAME
    SELECT * FROM raw.admob__mediation_daily
),
admob_winning AS (
    SELECT r.*, w.pulled_at AS won_at, w.pull_id AS won_pull_id, w.valid_from, w.valid_to
    FROM replayed AS w
    JOIN admob_rows AS r
        ON w.source = 'admob' AND r.stream = w.stream AND r.account_id = w.account_id
        AND r.pull_id = w.data_pull_id AND r.source_date = w.source_date
),
max_winning AS (
    SELECT r.*, w.pulled_at AS won_at, w.pull_id AS won_pull_id, w.valid_from, w.valid_to
    FROM replayed AS w
    JOIN raw.applovin_max__revenue_daily AS r
        ON w.source = 'applovin_max' AND r.stream = w.stream AND r.account_id = w.account_id
        AND r.pull_id = w.data_pull_id AND r.source_date = w.source_date
),
tenjin_winning AS (
    SELECT r.*, w.pulled_at AS won_at, w.pull_id AS won_pull_id, w.valid_from, w.valid_to
    FROM replayed AS w
    JOIN raw.tenjin__ad_revenue_daily AS r
        ON w.source = 'tenjin' AND r.stream = w.stream AND r.account_id = w.account_id
        AND r.pull_id = w.data_pull_id AND r.source_date = w.source_date
),
reported AS (
    SELECT
        source,
        account_id,
        CASE stream WHEN 'network_daily' THEN 'network' ELSE 'mediation' END AS report,
        source_date,
        source_tz,
        app_id,
        app_name,
        lower(platform) AS platform,
        country,
        ad_format,
        ad_source_id AS network_id,
        ad_source_name AS network,
        ad_unit_id,
        ad_unit_name,
        CAST(estimated_earnings AS DECIMAL(38, 9)) AS revenue,
        currency,
        impressions,
        clicks,
        ad_requests,
        matched_requests,
        warnings,
        CAST(NULL AS DECIMAL(38, 9)) AS ecpm,
        won_at,
        won_pull_id,
        valid_from,
        valid_to
    FROM admob_winning
    UNION ALL
    SELECT
        source,
        account_id,
        'max' AS report,
        source_date,
        source_tz,
        package_name AS app_id,
        application AS app_name,
        lower(platform) AS platform,
        upper(country) AS country,
        ad_format,
        CAST(NULL AS VARCHAR) AS network_id,
        network,
        ad_unit_id,
        ad_unit_name,
        CAST(estimated_revenue AS DECIMAL(38, 9)) AS revenue,
        currency,
        impressions,
        CAST(NULL AS BIGINT) AS clicks,
        CAST(NULL AS BIGINT) AS ad_requests,
        CAST(NULL AS BIGINT) AS matched_requests,
        CAST(NULL AS VARCHAR) AS warnings,
        CAST(ecpm AS DECIMAL(38, 9)) AS ecpm,
        won_at,
        won_pull_id,
        valid_from,
        valid_to
    FROM max_winning
    UNION ALL
    SELECT
        source,
        account_id,
        'tenjin' AS report,
        source_date,
        source_tz,
        app_id,
        app_name,
        lower(platform) AS platform,
        country,
        CAST(NULL AS VARCHAR) AS ad_format,
        CAST(ad_network_id AS VARCHAR) AS network_id,
        ad_network_name AS network,
        CAST(NULL AS VARCHAR) AS ad_unit_id,
        CAST(NULL AS VARCHAR) AS ad_unit_name,
        CAST(ad_revenue AS DECIMAL(38, 9)) AS revenue,
        currency,
        impressions,
        clicks,
        CAST(NULL AS BIGINT) AS ad_requests,
        CAST(NULL AS BIGINT) AS matched_requests,
        CAST(NULL AS VARCHAR) AS warnings,
        CAST(NULL AS DECIMAL(38, 9)) AS ecpm,
        won_at,
        won_pull_id,
        valid_from,
        valid_to
    FROM tenjin_winning
),
unit_bindings AS (
    SELECT
        source,
        selector_value AS ad_unit_id,
        project_id,
        CASE WHEN method = 'manual' THEN 0 ELSE 1 END AS method_rank
    FROM core.project_bindings
    WHERE source IN ('admob', 'applovin_max') AND selector_type = 'ad_unit'
),
unit_projects AS (
    SELECT
        source,
        ad_unit_id,
        CASE WHEN min(project_id) = max(project_id) THEN min(project_id) END AS project_id
    FROM (
        SELECT source, ad_unit_id, project_id
        FROM unit_bindings
        QUALIFY method_rank = min(method_rank) OVER (PARTITION BY source, ad_unit_id)
    )
    GROUP BY source, ad_unit_id
),
app_bindings AS (
    SELECT
        selector_value AS app_id,
        project_id,
        CASE WHEN method = 'manual' THEN 0 ELSE 1 END AS method_rank
    FROM core.project_bindings
    WHERE source = 'tenjin' AND selector_type = 'mmp_app'
),
app_projects AS (
    SELECT
        app_id,
        CASE WHEN min(project_id) = max(project_id) THEN min(project_id) END AS project_id
    FROM (
        SELECT app_id, project_id
        FROM app_bindings
        QUALIFY method_rank = min(method_rank) OVER (PARTITION BY app_id)
    )
    GROUP BY app_id
),
versioned AS (
    SELECT
        r.source AS source,
        r.account_id AS account_id,
        r.report AS report,
        r.source_date AS source_date,
        r.source_tz AS source_tz,
        r.app_id AS app_id,
        r.app_name AS app_name,
        r.platform AS platform,
        r.country AS country,
        r.ad_format AS ad_format,
        r.network_id AS network_id,
        r.network AS network,
        r.ad_unit_id AS ad_unit_id,
        r.ad_unit_name AS ad_unit_name,
        r.revenue AS revenue,
        r.currency AS currency,
        r.impressions AS impressions,
        r.clicks AS clicks,
        r.ad_requests AS ad_requests,
        r.matched_requests AS matched_requests,
        r.warnings AS warnings,
        r.ecpm AS ecpm,
        CASE WHEN r.source = 'tenjin' THEN a.project_id ELSE p.project_id END AS project_id,
        r.won_at AS pulled_at,
        r.won_pull_id AS pull_id,
        r.valid_from AS valid_from,
        r.valid_to AS valid_to
    FROM reported AS r
    LEFT JOIN unit_projects AS p ON p.source = r.source AND p.ad_unit_id = r.ad_unit_id
    LEFT JOIN app_projects AS a ON r.source = 'tenjin' AND a.app_id = r.account_id
),
keyed AS (
    -- per key (the core keys): is it still in core, and when did the last version that held it there end
    SELECT
        v.*,
        coalesce(bool_or(v.valid_to = CAST('infinity' AS TIMESTAMPTZ)) OVER (PARTITION BY 
            v.source, v.account_id, v.report, v.source_date, v.app_id, v.ad_unit_id, v.network_id,
            v.country, v.ad_format, v.platform
        ), false)
            AS key_current,
        max(v.valid_to) OVER (PARTITION BY 
            v.source, v.account_id, v.report, v.source_date, v.app_id, v.ad_unit_id, v.network_id,
            v.country, v.ad_format, v.platform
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
            k.source, k.account_id, k.report, k.source_date, k.source_tz, k.app_id, k.app_name, k.platform,
            k.country, k.ad_format, k.network_id, k.network, k.ad_unit_id, k.ad_unit_name, k.revenue,
            k.currency, k.impressions, k.clicks, k.ad_requests, k.matched_requests, k.warnings, k.ecpm,
            k.project_id
        ) END AS retracted_at
    FROM keyed AS k
)
SELECT
    r.source AS source,
    r.account_id AS account_id,
    r.report AS report,
    r.source_date AS source_date,
    r.source_tz AS source_tz,
    r.app_id AS app_id,
    r.app_name AS app_name,
    r.platform AS platform,
    r.country AS country,
    r.ad_format AS ad_format,
    r.network_id AS network_id,
    r.network AS network,
    r.ad_unit_id AS ad_unit_id,
    r.ad_unit_name AS ad_unit_name,
    r.revenue AS revenue,
    r.currency AS currency,
    r.impressions AS impressions,
    r.clicks AS clicks,
    r.ad_requests AS ad_requests,
    r.matched_requests AS matched_requests,
    r.warnings AS warnings,
    r.ecpm AS ecpm,
    r.project_id AS project_id,
    r.pulled_at AS pulled_at,
    r.pull_id AS pull_id,
    r.valid_from AS valid_from,
    r.valid_to AS valid_to,
    r.retracted_at AS retracted_at
FROM retracted AS r
-- stored by (valid_to, source_date) so zone maps skip superseded versions for a recent as_of (ADR-0026)
ORDER BY valid_to, source_date
