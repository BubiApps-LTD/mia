-- SPDX-License-Identifier: AGPL-3.0-only
-- grain: one row per event line of an MMP raw events report or event activity of an MMP raw upload, in every complete pull that held it
-- keys: mmp, app_id, report, source_date, appsflyer_id, adid, event_at, event_name, event_value, pull_id
-- partition: source_date
-- Every pull version of core.mmp_events (P7.15, V-02): the rows of every complete pull, the replacement rule
-- not applied. The model is core.mmp_events with each winner selection replayed in pulled_at order under the
-- core precedence: valid_from is the pulled_at at which a version became the one core shows, valid_to the
-- pulled_at at which the next winner replaced it ('infinity' while current; both NULL for a version that
-- never won). The open versions are core.mmp_events; retracted_at as in mia.lake.replacement.resolve.
-- project_id and other lookups (bindings, links) are today's, as in core. Nothing is computed (U-01).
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
        w.valid_from,
        w.valid_to,
        coalesce(r.media_source = 'Facebook Ads', FALSE) AS meta_attributed
    FROM replayed AS w
    JOIN reported AS r
        ON r.stream = w.stream AND r.account_id = w.account_id AND r.pull_id = w.data_pull_id
        AND r.source_date = w.source_date
),
app_bindings AS (
    SELECT
        source,
        selector_value AS app_id,
        project_id,
        CASE WHEN method = 'manual' THEN 0 ELSE 1 END AS method_rank
    FROM core.project_bindings
    WHERE source IN ('appsflyer', 'adjust') AND selector_type = 'mmp_app'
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
appsflyer_rows AS (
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
        r.won_pull_id AS pull_id,
        r.valid_from AS valid_from,
        r.valid_to AS valid_to
    FROM winning AS r
    LEFT JOIN app_projects AS p ON p.source = 'appsflyer' AND p.app_id = r.app_id
),
adjust_files AS (
    -- every copy of an uploaded file in pulled_at order: the newest copy replaces the file's lines in full
    SELECT
        account_id, source_file, pull_id, pulled_at AS valid_from,
        coalesce(
            lead(pulled_at) OVER (PARTITION BY account_id, source_file ORDER BY pulled_at, pull_id),
            CAST('infinity' AS TIMESTAMPTZ)
        ) AS valid_to
    FROM (
        SELECT DISTINCT account_id, source_file, pull_id, pulled_at
        FROM raw.adjust__raw_activities
        WHERE activity_kind IN ('event', 'uninstall', 'ad_revenue')
    )
),
adjust_latest AS (
    -- Adjust (C-15, P6.06): uploaded CSV lines of the events activity kinds; a re-written file is read
    -- again and each copy holds until the next
    SELECT
        r.*,
        f.valid_from,
        f.valid_to,
        coalesce(
            r.network_name IN (
                'Facebook Installs', 'Instagram Installs', 'Off-Facebook Installs',
                'Facebook Messenger Installs', 'Audience Network Installs'
            )
            OR r.fb_campaign_id IS NOT NULL OR r.fb_campaign_name IS NOT NULL,
            FALSE
        ) AS meta_attributed
    FROM raw.adjust__raw_activities AS r
    JOIN adjust_files AS f
        ON f.account_id = r.account_id AND f.source_file = r.source_file AND f.pull_id = r.pull_id
    WHERE r.activity_kind IN ('event', 'uninstall', 'ad_revenue')
),
adjust_rows AS (
    SELECT
        'adjust' AS mmp,
        r.app_token AS app_id,
        'cloud_storage_upload' AS report,
        r.source_date AS source_date,
        r.source_tz AS source_tz,
        r.created_at AS event_at,
        CASE WHEN r.activity_kind = 'event' THEN r.event_name ELSE r.activity_kind END AS event_name,
        CAST(r.revenue_float AS DECIMAL(38, 9)) AS event_revenue,
        r.currency AS event_revenue_currency,
        r.installed_at AS installed_at,
        coalesce(r.click_time, r.impression_time) AS touch_at,
        r.network_name AS media_source,
        r.partner_name AS agency,
        CASE WHEN NOT r.meta_attributed THEN r.campaign_name END AS campaign,
        CASE WHEN NOT r.meta_attributed THEN r.adgroup_name END AS adset,
        CASE WHEN NOT r.meta_attributed THEN r.creative_name END AS ad,
        upper(r.country) AS country,
        lower(r.os_name) AS platform,
        r.app_version AS app_version,
        r.adid AS adid,
        r.gps_adid AS advertising_id,
        r.idfa AS idfa,
        r.idfv AS idfv,
        r.android_id AS android_id,
        CASE WHEN r.meta_attributed THEN to_json(struct_pack(
            campaign := r.campaign_name, adgroup := r.adgroup_name, creative := r.creative_name,
            fb_account_id := r.fb_account_id, fb_campaign_name := r.fb_campaign_name,
            fb_campaign_id := r.fb_campaign_id, fb_adgroup_name := r.fb_adgroup_name,
            fb_adgroup_id := r.fb_adgroup_id, fb_ad_objective_name := r.fb_ad_objective_name
        ))::VARCHAR END AS meta_amm_fields,
        p.project_id AS project_id,
        r.pulled_at AS pulled_at,
        r.pull_id AS pull_id,
        r.valid_from AS valid_from,
        r.valid_to AS valid_to
    FROM adjust_latest AS r
    LEFT JOIN app_projects AS p ON p.source = 'adjust' AND p.app_id = r.app_token
),
versioned AS (
    SELECT
        mmp,
        app_id,
        report,
        source_date,
        source_tz,
        event_at,
        event_name,
        event_value,
        event_revenue,
        event_revenue_currency,
        installed_at,
        touch_at,
        media_source,
        agency,
        channel,
        campaign,
        campaign_id,
        adset,
        adset_id,
        ad,
        ad_id,
        is_retargeting,
        is_primary_attribution,
        country,
        platform,
        app_version,
        appsflyer_id,
        adid,
        customer_user_id,
        advertising_id,
        idfa,
        idfv,
        android_id,
        meta_amm_fields,
        project_id,
        pulled_at,
        pull_id,
        valid_from,
        valid_to
    FROM (
        SELECT * FROM appsflyer_rows
        UNION ALL BY NAME
        SELECT * FROM adjust_rows
    )
),
keyed AS (
    -- per key (the core keys): is it still in core, and when did the last version that held it there end
    SELECT
        v.*,
        coalesce(bool_or(v.valid_to = CAST('infinity' AS TIMESTAMPTZ)) OVER (PARTITION BY 
            v.mmp, v.app_id, v.report, v.source_date, v.appsflyer_id, v.adid, v.event_at, v.event_name,
            v.event_value
        ), false)
            AS key_current,
        max(v.valid_to) OVER (PARTITION BY 
            v.mmp, v.app_id, v.report, v.source_date, v.appsflyer_id, v.adid, v.event_at, v.event_name,
            v.event_value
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
            k.mmp, k.app_id, k.report, k.source_date, k.source_tz, k.event_at, k.event_name, k.event_value,
            k.event_revenue, k.event_revenue_currency, k.installed_at, k.touch_at, k.media_source, k.agency,
            k.channel, k.campaign, k.campaign_id, k.adset, k.adset_id, k.ad, k.ad_id, k.meta_amm_fields,
            k.is_retargeting, k.is_primary_attribution, k.country, k.platform, k.app_version, k.adid,
            k.appsflyer_id, k.customer_user_id, k.advertising_id, k.idfa, k.idfv, k.android_id, k.project_id
        ) END AS retracted_at
    FROM keyed AS k
)
SELECT
    r.mmp AS mmp,
    r.app_id AS app_id,
    r.report AS report,
    r.source_date AS source_date,
    r.source_tz AS source_tz,
    r.event_at AS event_at,
    r.event_name AS event_name,
    r.event_value AS event_value,
    r.event_revenue AS event_revenue,
    r.event_revenue_currency AS event_revenue_currency,
    r.installed_at AS installed_at,
    r.touch_at AS touch_at,
    r.media_source AS media_source,
    r.agency AS agency,
    r.channel AS channel,
    r.campaign AS campaign,
    r.campaign_id AS campaign_id,
    r.adset AS adset,
    r.adset_id AS adset_id,
    r.ad AS ad,
    r.ad_id AS ad_id,
    r.meta_amm_fields AS meta_amm_fields,
    r.is_retargeting AS is_retargeting,
    r.is_primary_attribution AS is_primary_attribution,
    r.country AS country,
    r.platform AS platform,
    r.app_version AS app_version,
    r.adid AS adid,
    r.appsflyer_id AS appsflyer_id,
    r.customer_user_id AS customer_user_id,
    r.advertising_id AS advertising_id,
    r.idfa AS idfa,
    r.idfv AS idfv,
    r.android_id AS android_id,
    r.project_id AS project_id,
    r.pulled_at AS pulled_at,
    r.pull_id AS pull_id,
    r.valid_from AS valid_from,
    r.valid_to AS valid_to,
    r.retracted_at AS retracted_at
FROM retracted AS r
-- stored by (valid_to, source_date) so zone maps skip superseded versions for a recent as_of (ADR-0026)
ORDER BY valid_to, source_date
