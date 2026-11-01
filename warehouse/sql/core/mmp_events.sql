-- SPDX-License-Identifier: AGPL-3.0-only
-- grain: one row per event line of an MMP raw events report
-- keys: mmp, app_id, report, source_date, appsflyer_id, event_at, event_name, event_value
-- partition: source_date
-- In-app events, uninstalls and ad revenue events as the MMP's raw data reports them. AppsFlyer (C-14,
-- P6.05): the Raw Data Pull API in_app_events_report and organic_in_app_events_report, the
-- uninstall_events_report and ad_revenue_raw, read only when the app's package includes them
-- (raw.appsflyer__plan_access). replace_scope (V-02) by app day like core.mmp_installs. The revenue is the
-- amount and currency the SDK sent (V-04); AppsFlyer's USD conversion stays in raw (event_revenue_usd).
-- Nothing is computed (U-01). Meta-attributed rows keep their campaign, ad set and ad only in
-- meta_amm_fields, hidden from agents (ADR-0030, M-12). project_id from the appsflyer mmp_app binding (U-09).
WITH pulls AS (
    SELECT stream, account_id, pull_id, data_pull_id, pulled_at, window_start, window_end
    FROM raw.published_pulls
    WHERE source = 'appsflyer'
        AND stream IN ('in_app_events', 'organic_in_app_events', 'uninstalls', 'ad_revenue')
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
    SELECT * FROM raw.appsflyer__in_app_events
    UNION ALL BY NAME
    SELECT * FROM raw.appsflyer__organic_in_app_events
    UNION ALL BY NAME
    SELECT * FROM raw.appsflyer__uninstalls
    UNION ALL BY NAME
    SELECT * FROM raw.appsflyer__ad_revenue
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
    r.event_time AS event_at,
    r.event_name AS event_name,
    r.event_value AS event_value,
    CAST(r.event_revenue AS DECIMAL(38, 9)) AS event_revenue,
    r.event_revenue_currency AS event_revenue_currency,
    r.install_time AS installed_at,
    r.attributed_touch_time AS touch_at,
    r.media_source AS media_source,
    r.partner AS agency,
    r.channel AS channel,
    CASE WHEN NOT r.meta_attributed THEN r.campaign END AS campaign,
    CASE WHEN NOT r.meta_attributed THEN r.campaign_id END AS campaign_id,
    CASE WHEN NOT r.meta_attributed THEN r.adset END AS adset,
    CASE WHEN NOT r.meta_attributed THEN r.adset_id END AS adset_id,
    CASE WHEN NOT r.meta_attributed THEN r.ad END AS ad,
    CASE WHEN NOT r.meta_attributed THEN r.ad_id END AS ad_id,
    CASE lower(r.is_retargeting) WHEN 'true' THEN TRUE WHEN 'false' THEN FALSE END AS is_retargeting,
    CASE lower(r.is_primary_attribution) WHEN 'true' THEN TRUE WHEN 'false' THEN FALSE END
        AS is_primary_attribution,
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
