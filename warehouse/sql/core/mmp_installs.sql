-- SPDX-License-Identifier: AGPL-3.0-only
-- grain: one row per install line of an MMP raw installs report
-- keys: mmp, app_id, report, source_date, appsflyer_id, installed_at, conversion_type
-- partition: source_date
-- Installs as the MMP's raw data reports them. AppsFlyer (C-14, P6.05): the Raw Data Pull API
-- installs_report (non-organic, attributed) and organic_installs_report, read only when the app's package
-- includes raw data (raw.appsflyer__plan_access). replace_scope (V-02): an app day is replaced in full by
-- the newest pull of it (the day before yesterday is re-read once), also when that pull has no row; a day
-- that reached the 1,000,000-line limit was read hour by hour before it was written. Times are UTC. The
-- attribution is AppsFlyer's claim; MIA arbitrates nothing (U-01, V-07). Meta-attributed rows (media source
-- Facebook Ads) keep their campaign, ad set and ad only in meta_amm_fields, hidden from agents until the
-- legal review (ADR-0030, M-12). project_id from the appsflyer mmp_app binding (U-09).
WITH pulls AS (
    SELECT stream, account_id, pull_id, data_pull_id, pulled_at, window_start, window_end
    FROM raw.published_pulls
    WHERE source = 'appsflyer' AND stream IN ('installs', 'organic_installs')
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
    SELECT * FROM raw.appsflyer__installs
    UNION ALL BY NAME
    SELECT * FROM raw.appsflyer__organic_installs
),
winning AS (
    SELECT
        r.*,
        w.pulled_at AS won_at,
        w.pull_id AS won_pull_id,
        coalesce(r.media_source = 'Facebook Ads', FALSE) AS meta_attributed
    FROM winners AS w
    JOIN reported AS r
        ON r.stream = w.stream AND r.account_id = w.account_id AND r.pull_id = w.data_pull_id
        AND r.source_date = w.source_date
),
app_bindings AS (
    SELECT
        selector_value AS app_id,
        project_id,
        CASE WHEN method = 'manual' THEN 0 ELSE 1 END AS method_rank
    FROM core.project_bindings
    WHERE source = 'appsflyer' AND selector_type = 'mmp_app'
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
    'appsflyer' AS mmp,
    r.app_id AS app_id,
    r.report AS report,
    r.source_date AS source_date,
    r.source_tz AS source_tz,
    r.install_time AS installed_at,
    r.attributed_touch_time AS touch_at,
    r.attributed_touch_type AS touch_type,
    r.conversion_type AS conversion_type,
    r.media_source AS media_source,
    r.partner AS agency,
    r.channel AS channel,
    CASE WHEN NOT r.meta_attributed THEN r.campaign END AS campaign,
    CASE WHEN NOT r.meta_attributed THEN r.campaign_id END AS campaign_id,
    CASE WHEN NOT r.meta_attributed THEN r.adset END AS adset,
    CASE WHEN NOT r.meta_attributed THEN r.adset_id END AS adset_id,
    CASE WHEN NOT r.meta_attributed THEN r.ad END AS ad,
    CASE WHEN NOT r.meta_attributed THEN r.ad_id END AS ad_id,
    r.site_id AS site_id,
    r.keywords AS keywords,
    r.match_type AS match_type,
    r.attribution_lookback AS attribution_lookback,
    CASE lower(r.is_retargeting) WHEN 'true' THEN TRUE WHEN 'false' THEN FALSE END AS is_retargeting,
    CASE lower(r.is_primary_attribution) WHEN 'true' THEN TRUE WHEN 'false' THEN FALSE END
        AS is_primary_attribution,
    r.cost_model AS cost_model,
    CAST(r.cost_value AS DECIMAL(38, 9)) AS cost_value,
    r.cost_currency AS cost_currency,
    r.country_code AS country,
    lower(r.platform) AS platform,
    r.app_version AS app_version,
    r.appsflyer_id AS appsflyer_id,
    r.customer_user_id AS customer_user_id,
    r.advertising_id AS advertising_id,
    r.idfa AS idfa,
    r.idfv AS idfv,
    r.android_id AS android_id,
    CASE WHEN r.meta_attributed THEN to_json(struct_pack(
        campaign := r.campaign, campaign_id := r.campaign_id, adset := r.adset, adset_id := r.adset_id,
        ad := r.ad, ad_id := r.ad_id
    ))::VARCHAR END AS meta_amm_fields,
    p.project_id AS project_id,
    r.won_at AS pulled_at,
    r.won_pull_id AS pull_id
FROM winning AS r
LEFT JOIN app_projects AS p ON p.app_id = r.app_id
