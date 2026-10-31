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
WITH pulls AS (
    -- every published report pull; an unchanged pull reads its rows from data_pull_id (V-08)
    SELECT stream, account_id, pull_id, data_pull_id, pulled_at, window_start, window_end
    FROM raw.published_pulls
    WHERE source = 'admob' AND stream IN ('network_daily', 'mediation_daily')
),
covered AS (
    SELECT
        stream, account_id, pull_id, data_pull_id, pulled_at,
        CAST(unnest(generate_series(window_start, window_end, INTERVAL 1 DAY)) AS DATE) AS source_date
    FROM pulls
    WHERE window_start IS NOT NULL AND window_end IS NOT NULL
),
winners AS (
    SELECT *
    FROM covered
    QUALIFY row_number() OVER (
        PARTITION BY stream, account_id, source_date ORDER BY pulled_at DESC, pull_id DESC
    ) = 1
),
reported AS (
    SELECT * FROM raw.admob__network_daily
    UNION ALL BY NAME
    SELECT * FROM raw.admob__mediation_daily
),
winning AS (
    SELECT r.*, w.pulled_at AS won_at, w.pull_id AS won_pull_id
    FROM winners AS w
    JOIN reported AS r
        ON r.stream = w.stream AND r.account_id = w.account_id AND r.pull_id = w.data_pull_id
        AND r.source_date = w.source_date
),
unit_bindings AS (
    SELECT
        selector_value AS ad_unit_id,
        project_id,
        CASE WHEN method = 'manual' THEN 0 ELSE 1 END AS method_rank
    FROM core.project_bindings
    WHERE source = 'admob' AND selector_type = 'ad_unit'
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
)
SELECT
    r.source AS source,
    r.account_id AS account_id,
    CASE r.stream WHEN 'network_daily' THEN 'network' ELSE 'mediation' END AS report,
    r.source_date AS source_date,
    r.source_tz AS source_tz,
    r.app_id AS app_id,
    r.app_name AS app_name,
    lower(r.platform) AS platform,
    r.country AS country,
    r.ad_format AS ad_format,
    r.ad_source_id AS network_id,
    r.ad_source_name AS network,
    r.ad_unit_id AS ad_unit_id,
    r.ad_unit_name AS ad_unit_name,
    CAST(r.estimated_earnings AS DECIMAL(38, 9)) AS revenue,
    r.currency AS currency,
    r.impressions AS impressions,
    r.clicks AS clicks,
    r.ad_requests AS ad_requests,
    r.matched_requests AS matched_requests,
    r.warnings AS warnings,
    p.project_id AS project_id,
    r.won_at AS pulled_at,
    r.won_pull_id AS pull_id
FROM winning AS r
LEFT JOIN unit_projects AS p ON p.ad_unit_id = r.ad_unit_id
