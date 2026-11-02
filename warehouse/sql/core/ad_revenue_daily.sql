-- SPDX-License-Identifier: AGPL-3.0-only
-- grain: one row per ad revenue source report, account day, app, ad unit, ad source, country, format and platform
-- keys: source, account_id, report, source_date, app_id, ad_unit_id, network_id, country, ad_format, platform
-- partition: source_date
-- Ad revenue as the ad revenue sources report it. AdMob (C-12, P5.04): the network report (report
-- 'network', the AdMob Network only) and the mediation report (report 'mediation', every ad source of the
-- mediation groups, the AdMob Network included); the two overlap and are never added. replace_scope (V-02):
-- an account day of a report is replaced in full by the newest pull whose window covers it, also when that
-- pull has no row for the day, so estimated earnings AdMob finalized later replace the earlier estimate.
-- Revenue stays in the account's reporting currency (V-04); nothing is computed (U-01). Days are the
-- account's reporting time zone days (source_tz). project_id comes from the ad_unit binding of the ad unit;
-- a manual binding overrides automatic ones and an ad unit bound to several projects has none (U-09).
-- AppLovin MAX (C-13, P5.05): Revenue Reporting (report 'max', every network of the MAX mediation) per UTC
-- day in USD with AppLovin's own ecpm (vendor_computed); replace_scope by account day like AdMob; the ad
-- unit's project from its applovin_max ad_unit binding. A MAX network row (e.g. ADMOB_BIDDING) can be the same
-- revenue an AdMob report holds: sources overlap and are never added. ecpm, clicks and requests are NULL
-- where a source does not report them.
-- Tenjin (C-16, P6.07): the Reporting Metrics API ad revenue report (report 'tenjin') per UTC day, app,
-- channel and country in USD as Tenjin received it from the ad networks; no ad unit or format; replace_scope by
-- app day (7 days re-read); project_id from the app's tenjin mmp_app binding. It can hold the same revenue as
-- an AdMob or MAX report and is never added to them.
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
winners AS (
    SELECT *
    FROM covered
    QUALIFY row_number() OVER (
        PARTITION BY source, stream, account_id, source_date ORDER BY pulled_at DESC, pull_id DESC
    ) = 1
),
admob_rows AS (
    SELECT * FROM raw.admob__network_daily
    UNION ALL BY NAME
    SELECT * FROM raw.admob__mediation_daily
),
admob_winning AS (
    SELECT r.*, w.pulled_at AS won_at, w.pull_id AS won_pull_id
    FROM winners AS w
    JOIN admob_rows AS r
        ON w.source = 'admob' AND r.stream = w.stream AND r.account_id = w.account_id
        AND r.pull_id = w.data_pull_id AND r.source_date = w.source_date
),
max_winning AS (
    SELECT r.*, w.pulled_at AS won_at, w.pull_id AS won_pull_id
    FROM winners AS w
    JOIN raw.applovin_max__revenue_daily AS r
        ON w.source = 'applovin_max' AND r.stream = w.stream AND r.account_id = w.account_id
        AND r.pull_id = w.data_pull_id AND r.source_date = w.source_date
),
tenjin_winning AS (
    SELECT r.*, w.pulled_at AS won_at, w.pull_id AS won_pull_id
    FROM winners AS w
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
        won_pull_id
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
        won_pull_id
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
        won_pull_id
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
    CASE WHEN r.source = 'tenjin' THEN a.project_id ELSE p.project_id END AS project_id,
    r.won_at AS pulled_at,
    r.won_pull_id AS pull_id
FROM reported AS r
LEFT JOIN unit_projects AS p ON p.source = r.source AND p.ad_unit_id = r.ad_unit_id
LEFT JOIN app_projects AS a ON r.source = 'tenjin' AND a.app_id = r.account_id
