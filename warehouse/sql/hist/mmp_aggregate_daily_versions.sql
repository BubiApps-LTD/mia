-- SPDX-License-Identifier: AGPL-3.0-only
-- grain: one row per MMP aggregate report line, app, report, UTC day, agency, media source, campaign and country, in every complete pull that held it
-- keys: mmp, app_id, report, source_date, agency, media_source, campaign, country, pull_id
-- partition: source_date
-- Every pull version of core.mmp_aggregate_daily (P7.15, V-02): the rows of every complete pull, the
-- replacement rule not applied. The model is core.mmp_aggregate_daily with each winner selection replayed in
-- pulled_at order under the core precedence: valid_from is the pulled_at at which a version became the one
-- core shows, valid_to the pulled_at at which the next winner replaced it ('infinity' while current; both
-- NULL for a version that never won). The open versions are core.mmp_aggregate_daily; retracted_at as in
-- mia.lake.replacement.resolve. project_id and other lookups (bindings, links) are today's, as in core.
-- Nothing is computed (U-01).
WITH pulls AS (
    -- every published aggregate pull; an unchanged pull reads its rows from data_pull_id (V-08)
    SELECT source, stream, account_id, pull_id, data_pull_id, pulled_at, window_start, window_end
    FROM raw.published_pulls
    WHERE (source = 'appsflyer' AND stream IN ('agg_geo_by_date', 'agg_partners_by_date'))
        OR (source = 'adjust' AND stream = 'report_daily')
        OR (source = 'tenjin' AND stream = 'spend_daily')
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
appsflyer AS (
    SELECT * FROM raw.appsflyer__agg_geo_by_date
    UNION ALL BY NAME
    SELECT * FROM raw.appsflyer__agg_partners_by_date
),
reported AS (
    SELECT
        source, stream, account_id, pull_id, source_date, source_tz, app_id, report, agency, media_source,
        campaign, country, impressions, clicks, installs, sessions, loyal_users,
        CAST(total_revenue AS DECIMAL(38, 9)) AS total_revenue,
        CAST(total_cost AS DECIMAL(38, 9)) AS total_cost,
        currency,
        CAST(NULL AS VARCHAR) AS attribution_source,
        CAST(NULL AS VARCHAR) AS cohort_maturity
    FROM appsflyer
    UNION ALL BY NAME
    SELECT
        source, stream, account_id, pull_id, source_date, source_tz,
        app_token AS app_id,
        'parquet_report' AS report,
        CAST(NULL AS VARCHAR) AS agency,
        network AS media_source,
        campaign,
        country_code AS country,
        impressions, clicks, installs, sessions,
        CAST(NULL AS BIGINT) AS loyal_users,
        CAST(all_revenue AS DECIMAL(38, 9)) AS total_revenue,
        CAST(cost AS DECIMAL(38, 9)) AS total_cost,
        currency, attribution_source, cohort_maturity
    FROM raw.adjust__report_daily
    UNION ALL BY NAME
    SELECT
        source, stream, account_id, pull_id, source_date, source_tz,
        app_id,
        'spend' AS report,
        CAST(NULL AS VARCHAR) AS agency,
        ad_network_name AS media_source,
        campaign_name AS campaign,
        country,
        tracked_impressions AS impressions,
        tracked_clicks AS clicks,
        tracked_installs AS installs,
        CAST(NULL AS BIGINT) AS sessions,
        CAST(NULL AS BIGINT) AS loyal_users,
        CAST(NULL AS DECIMAL(38, 9)) AS total_revenue,
        CAST(spend AS DECIMAL(38, 9)) AS total_cost,
        currency,
        CAST(NULL AS VARCHAR) AS attribution_source,
        CAST(NULL AS VARCHAR) AS cohort_maturity
    FROM raw.tenjin__spend_daily
),
winning AS (
    SELECT r.*, w.pulled_at AS won_at, w.pull_id AS won_pull_id, w.valid_from, w.valid_to
    FROM replayed AS w
    JOIN reported AS r
        ON r.source = w.source AND r.stream = w.stream AND r.account_id = w.account_id AND r.pull_id = w.data_pull_id
        AND r.source_date = w.source_date
),
app_bindings AS (
    SELECT
        source,
        selector_value AS app_id,
        project_id,
        CASE WHEN method = 'manual' THEN 0 ELSE 1 END AS method_rank
    FROM core.project_bindings
    WHERE source IN ('appsflyer', 'adjust', 'tenjin') AND selector_type = 'mmp_app'
),
app_projects AS (
    SELECT
        source,
        app_id,
        CASE WHEN min(project_id) = max(project_id) THEN min(project_id) END AS project_id
    FROM (
        SELECT source, app_id, project_id
        FROM app_bindings
        QUALIFY method_rank = min(method_rank) OVER (PARTITION BY source, app_id)
    )
    GROUP BY source, app_id
),
versioned AS (
    SELECT
        r.source AS mmp,
        r.app_id AS app_id,
        r.report AS report,
        r.source_date AS source_date,
        r.source_tz AS source_tz,
        r.agency AS agency,
        r.media_source AS media_source,
        r.campaign AS campaign,
        r.country AS country,
        r.impressions AS impressions,
        r.clicks AS clicks,
        r.installs AS installs,
        r.sessions AS sessions,
        r.loyal_users AS loyal_users,
        CAST(r.total_revenue AS DECIMAL(38, 9)) AS total_revenue,
        CAST(r.total_cost AS DECIMAL(38, 9)) AS total_cost,
        r.currency AS currency,
        r.attribution_source AS attribution_source,
        r.cohort_maturity AS cohort_maturity,
        p.project_id AS project_id,
        r.won_at AS pulled_at,
        r.won_pull_id AS pull_id,
        r.valid_from AS valid_from,
        r.valid_to AS valid_to
    FROM winning AS r
    LEFT JOIN app_projects AS p ON p.source = r.source AND p.app_id = r.app_id
),
keyed AS (
    -- per key (the core keys): is it still in core, and when did the last version that held it there end
    SELECT
        v.*,
        coalesce(bool_or(v.valid_to = CAST('infinity' AS TIMESTAMPTZ)) OVER (PARTITION BY 
            v.mmp, v.app_id, v.report, v.source_date, v.agency, v.media_source, v.campaign, v.country
        ), false)
            AS key_current,
        max(v.valid_to) OVER (PARTITION BY 
            v.mmp, v.app_id, v.report, v.source_date, v.agency, v.media_source, v.campaign, v.country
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
            k.mmp, k.app_id, k.report, k.source_date, k.source_tz, k.agency, k.media_source, k.campaign,
            k.country, k.impressions, k.clicks, k.installs, k.sessions, k.loyal_users, k.total_revenue,
            k.total_cost, k.currency, k.attribution_source, k.cohort_maturity, k.project_id
        ) END AS retracted_at
    FROM keyed AS k
)
SELECT
    r.mmp AS mmp,
    r.app_id AS app_id,
    r.report AS report,
    r.source_date AS source_date,
    r.source_tz AS source_tz,
    r.agency AS agency,
    r.media_source AS media_source,
    r.campaign AS campaign,
    r.country AS country,
    r.impressions AS impressions,
    r.clicks AS clicks,
    r.installs AS installs,
    r.sessions AS sessions,
    r.loyal_users AS loyal_users,
    r.total_revenue AS total_revenue,
    r.total_cost AS total_cost,
    r.currency AS currency,
    r.attribution_source AS attribution_source,
    r.cohort_maturity AS cohort_maturity,
    r.project_id AS project_id,
    r.pulled_at AS pulled_at,
    r.pull_id AS pull_id,
    r.valid_from AS valid_from,
    r.valid_to AS valid_to,
    r.retracted_at AS retracted_at
FROM retracted AS r
-- stored by (valid_to, source_date) so zone maps skip superseded versions for a recent as_of (ADR-0026)
ORDER BY valid_to, source_date
