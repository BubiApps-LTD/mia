-- SPDX-License-Identifier: AGPL-3.0-only
-- grain: one row per MMP aggregate report line, app, report, UTC day, agency, media source, campaign and country
-- keys: mmp, app_id, report, source_date, agency, media_source, campaign, country
-- partition: source_date
-- Attribution counts, revenue and cost as the MMP reports them per day. AppsFlyer (C-14, P6.05): the
-- Aggregate Pull API geo_by_date_report (with country) and partners_by_date_report (no country); the two
-- reports hold the same installs summed differently and are never added. replace_scope (V-02): an app day
-- of a report is replaced in full by the newest pull whose window covers it (the last 14 days are re-read),
-- also when that pull has no row for the day. Days are UTC and money USD as AppsFlyer reports them (V-04);
-- AppsFlyer's ratios and per-event columns stay in raw extra_columns; nothing is computed (U-01).
-- Adjust (C-15, P6.06): the Report Service parquet_report per UTC day, network (media_source), campaign and
-- country, asked with attribution_source dynamic and cohort_maturity immature (both kept per row); cost and
-- all revenue in USD; the same replace_scope rule per app day.
-- Tenjin (C-16, P6.07): the Reporting Metrics API spend report per UTC day, campaign and country; media_source
-- is Tenjin's channel, installs, clicks and impressions are Tenjin's tracked counts (the ad network's own
-- counts stay in raw), total_cost is spend in USD and total_revenue is NULL (Tenjin's revenue is cohort
-- based, core.vendor_charts); the last 7 days are re-read and the same replace_scope rule applies.
-- project_id comes from the mmp_app binding of the app under its own source; a manual binding overrides
-- automatic ones and an app bound to several projects has none (U-09).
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
winners AS (
    SELECT *
    FROM covered
    QUALIFY row_number() OVER (
        PARTITION BY source, stream, account_id, source_date ORDER BY pulled_at DESC, pull_id DESC
    ) = 1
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
    SELECT r.*, w.pulled_at AS won_at, w.pull_id AS won_pull_id
    FROM winners AS w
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
)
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
    r.won_pull_id AS pull_id
FROM winning AS r
LEFT JOIN app_projects AS p ON p.source = r.source AND p.app_id = r.app_id
