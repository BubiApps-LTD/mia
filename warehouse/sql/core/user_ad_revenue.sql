-- SPDX-License-Identifier: AGPL-3.0-only
-- grain: one row per ad revenue source account, UTC day, app, ad unit, placement and user as the source reports it
-- keys: source, account_id, source_date, app_id, platform, ad_unit_id, placement, advertising_id, idfv, user_id
-- partition: source_date
-- Ad revenue per user as the ad revenue sources report it. AppLovin MAX (C-13, P5.05): the aggregated
-- User-Level Ad Revenue report (one CSV line per user and ad unit) of every app with revenue on the UTC day.
-- replace_scope (V-02): an account day is replaced in full by the newest pull whose window covers it, also
-- when that pull has no row. Revenue stays in USD (V-04); nothing is computed or matched (U-01, V-07): the
-- device and user IDs are the ones AppLovin reports. project_id comes from the applovin_max ad_unit binding of
-- the ad unit; a manual binding overrides automatic ones and an ad unit bound to several projects has none
-- (U-09).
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
winners AS (
    SELECT *
    FROM covered
    QUALIFY row_number() OVER (
        PARTITION BY stream, account_id, source_date ORDER BY pulled_at DESC, pull_id DESC
    ) = 1
),
winning AS (
    SELECT r.*, w.pulled_at AS won_at, w.pull_id AS won_pull_id
    FROM winners AS w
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
)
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
    r.won_pull_id AS pull_id
FROM winning AS r
LEFT JOIN unit_projects AS p ON p.ad_unit_id = r.ad_unit_id
