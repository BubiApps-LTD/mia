-- SPDX-License-Identifier: AGPL-3.0-only
-- grain: one row per source, account, campaign, source day, postback and measure as the source reports it
-- keys: source, account_id, report, campaign_id, campaign_name, media_source, source_date, postback_sequence, fine_value, coarse_value, source_identifier, sk_ad_network_id, source_app_id, winning, redownload, fidelity_type, line_ref, measure
-- partition: source_date
-- Apple attribution postbacks (SKAdNetwork; AdAttributionKit when a source labels it) as each ad network or
-- MMP reports them (P6.08, ADR-0030 SP-17). Every source describes the same installs its own way: rows of
-- different sources, measures or date bases overlap and are never added (U-01). A field the source does not
-- report is NULL. Sources:
-- google_ads (C-08) skan_daily: Google's SKAN postback segments; measures sk_ad_network_installs and
--   sk_ad_network_total_conversions; attribution_credit WON/CONTRIBUTED is winning, user_type REINSTALLER is
--   redownload, ad_event_type INTERACTION/VIEW is fidelity_type 1/0.
-- meta_ads (C-09) skan_daily: Meta's skan_campaign_id (source_identifier) and skan_conversion_id
--   (fine_value) breakdowns; one measure per Meta action type.
-- appsflyer (C-14) skan_daily: the SKAN aggregated performance report per install day (date_basis install),
--   one measure per numeric report column (installs, postbacks...).
-- adjust (C-15) raw_activities: every SKAN activity line (activity_kind sk_*) of the cloud storage upload
--   files with the sk_* placeholders the user's CSV definition has; one row per postback (line_ref is the
--   file and line, value_count 1, measure the activity kind), day of arrival at Adjust (date_basis arrival);
--   a re-written file keeps only its newest copy. Meta network lines keep no campaign name (AMM, M-12).
-- adjust (C-15) skad_daily (P6.11): the Report Service skad_* postback counts per app, day, network and
--   campaign (report skad), one measure per metric the Filters Data endpoint offered.
-- tenjin (C-16) skan_ad_network_daily, sk_ad_network_daily, skan_apple_daily (P6.11): Tenjin's three SKAN
--   reports (report = the report's name) per day, channel, campaign, conversion value, fidelity type, SKAN
--   network, SKAN campaign and source app; assists are did-win false (winning FALSE), conversion counts
--   winning postbacks; first_download_* / redownload_* state redownload.
-- replace_scope (V-02) for the daily streams: the newest pull whose window covers an account day replaces it
-- in full. project_id: ad network campaigns from link.campaign_app, MMP apps from the mmp_app binding under
-- their own source (a manual binding overrides automatic ones; several projects give none, U-09).
WITH pulls AS (
    -- every published daily SKAN pull; an unchanged pull reads its rows from data_pull_id (V-08)
    SELECT source, stream, account_id, pull_id, data_pull_id, pulled_at, source_revision, window_start, window_end
    FROM raw.published_pulls
    WHERE (stream = 'skan_daily' AND source IN ('google_ads', 'meta_ads', 'appsflyer'))
        OR (source = 'adjust' AND stream = 'skad_daily')
        OR (source = 'tenjin' AND stream IN ('skan_ad_network_daily', 'sk_ad_network_daily', 'skan_apple_daily'))
),
covered AS (
    SELECT
        source, stream, account_id, pull_id, data_pull_id, pulled_at, source_revision,
        CAST(unnest(generate_series(window_start, window_end, INTERVAL 1 DAY)) AS DATE) AS source_date
    FROM pulls
    WHERE window_start IS NOT NULL AND window_end IS NOT NULL
),
winners AS (
    SELECT *
    FROM covered
    QUALIFY row_number() OVER (
        PARTITION BY source, stream, account_id, source_date
        ORDER BY source_revision DESC NULLS LAST, pulled_at DESC, pull_id DESC
    ) = 1
),
google AS (
    SELECT
        r.source, r.account_id, r.pull_id, r.source_date, r.source_tz,
        CAST(NULL AS VARCHAR) AS app_id,
        r.campaign_id,
        CAST(NULL AS VARCHAR) AS campaign_name,
        CAST(NULL AS VARCHAR) AS media_source,
        CAST(NULL AS VARCHAR) AS country,
        CAST(NULL AS VARCHAR) AS date_basis,
        CAST(NULL AS VARCHAR) AS version,
        r.postback_sequence_index AS postback_sequence,
        r.fine_conversion_value AS fine_value,
        CASE WHEN lower(r.coarse_conversion_value) IN ('low', 'medium', 'high')
            THEN lower(r.coarse_conversion_value) END AS coarse_value,
        CAST(NULL AS VARCHAR) AS source_identifier,
        r.source_app_id,
        CASE r.attribution_credit WHEN 'WON' THEN TRUE WHEN 'CONTRIBUTED' THEN FALSE END AS winning,
        CASE r.user_type WHEN 'REINSTALLER' THEN TRUE WHEN 'NEW_INSTALLER' THEN FALSE END AS redownload,
        CASE r.ad_event_type WHEN 'INTERACTION' THEN '1' WHEN 'VIEW' THEN '0' END AS fidelity_type,
        CAST(NULL AS VARCHAR) AS line_ref,
        m.measure,
        CAST(m.value_count AS DECIMAL(38, 9)) AS value_count
    FROM raw.google_ads__skan_daily AS r
    CROSS JOIN LATERAL (
        VALUES
            ('sk_ad_network_installs', r.sk_ad_network_installs),
            ('sk_ad_network_total_conversions', r.sk_ad_network_total_conversions)
    ) AS m (measure, value_count)
),
meta AS (
    SELECT
        r.source, r.account_id, r.pull_id, r.source_date, r.source_tz,
        CAST(NULL AS VARCHAR) AS app_id,
        r.campaign_id,
        CAST(NULL AS VARCHAR) AS campaign_name,
        CAST(NULL AS VARCHAR) AS media_source,
        CAST(NULL AS VARCHAR) AS country,
        CAST(NULL AS VARCHAR) AS date_basis,
        CAST(NULL AS VARCHAR) AS version,
        CAST(NULL AS BIGINT) AS postback_sequence,
        TRY_CAST(r.skan_conversion_id AS BIGINT) AS fine_value,
        CAST(NULL AS VARCHAR) AS coarse_value,
        r.skan_campaign_id AS source_identifier,
        CAST(NULL AS VARCHAR) AS source_app_id,
        CAST(NULL AS BOOLEAN) AS winning,
        CAST(NULL AS BOOLEAN) AS redownload,
        CAST(NULL AS VARCHAR) AS fidelity_type,
        CAST(NULL AS VARCHAR) AS line_ref,
        r.action_type AS measure,
        CAST(r.value_count AS DECIMAL(38, 9)) AS value_count
    FROM raw.meta_ads__skan_daily AS r
),
adjust_skad AS (
    SELECT
        r.source, r.account_id, r.pull_id, r.source_date, r.source_tz,
        r.app_token AS app_id,
        CAST(NULL AS VARCHAR) AS campaign_id,
        r.campaign AS campaign_name,
        r.network AS media_source,
        CAST(NULL AS VARCHAR) AS country,
        CAST(NULL AS VARCHAR) AS date_basis,
        CAST(NULL AS VARCHAR) AS version,
        CAST(NULL AS BIGINT) AS postback_sequence,
        CAST(NULL AS BIGINT) AS fine_value,
        CAST(NULL AS VARCHAR) AS coarse_value,
        CAST(NULL AS VARCHAR) AS source_identifier,
        CAST(NULL AS VARCHAR) AS sk_ad_network_id,
        CAST(NULL AS VARCHAR) AS source_app_id,
        CAST(NULL AS BOOLEAN) AS winning,
        CAST(NULL AS BOOLEAN) AS redownload,
        CAST(NULL AS VARCHAR) AS fidelity_type,
        CAST(NULL AS VARCHAR) AS line_ref,
        'skad' AS report,
        r.measure,
        CAST(r.value AS DECIMAL(38, 9)) AS value_count
    FROM raw.adjust__skad_daily AS r
),
tenjin AS (
    SELECT
        r.source, r.account_id, r.pull_id, r.source_date, r.source_tz,
        r.app_id,
        r.campaign_id,
        r.campaign_name,
        r.ad_network_name AS media_source,
        CAST(NULL AS VARCHAR) AS country,
        CAST(NULL AS VARCHAR) AS date_basis,
        CAST(NULL AS VARCHAR) AS version,
        CAST(NULL AS BIGINT) AS postback_sequence,
        r.conversion_value AS fine_value,
        CAST(NULL AS VARCHAR) AS coarse_value,
        r.sk_campaign_id AS source_identifier,
        r.sk_ad_network_id,
        r.sk_source_app_id AS source_app_id,
        r.measure NOT IN ('assists', 'first_download_assists', 'redownload_assists') AS winning,
        CASE
            WHEN starts_with(r.measure, 'redownload_') THEN TRUE
            WHEN starts_with(r.measure, 'first_download_') THEN FALSE
        END AS redownload,
        CAST(r.fidelity_type AS VARCHAR) AS fidelity_type,
        CAST(NULL AS VARCHAR) AS line_ref,
        r.report,
        r.measure,
        CAST(r.value AS DECIMAL(38, 9)) AS value_count
    FROM (
        SELECT * FROM raw.tenjin__skan_ad_network_daily
        UNION ALL BY NAME
        SELECT * FROM raw.tenjin__sk_ad_network_daily
        UNION ALL BY NAME
        SELECT * FROM raw.tenjin__skan_apple_daily
    ) AS r
),
appsflyer AS (
    SELECT
        r.source, r.account_id, r.pull_id, r.source_date, r.source_tz,
        r.app_id,
        r.campaign_id,
        r.campaign AS campaign_name,
        r.media_source,
        r.country,
        r.date_type AS date_basis,
        r.skan_version AS version,
        r.postback_sequence,
        r.fine_value,
        r.coarse_value,
        r.source_identifier,
        r.source_app_id,
        r.did_win AS winning,
        r.redownload,
        r.fidelity_type,
        CAST(r.line_number AS VARCHAR) AS line_ref,
        r.measure,
        CAST(r.value AS DECIMAL(38, 9)) AS value_count
    FROM raw.appsflyer__skan_daily AS r
),
reported AS (
    SELECT * FROM google
    UNION ALL BY NAME
    SELECT * FROM meta
    UNION ALL BY NAME
    SELECT * FROM appsflyer
    UNION ALL BY NAME
    SELECT * FROM adjust_skad
    UNION ALL BY NAME
    SELECT * FROM tenjin
),
winning_rows AS (
    SELECT r.*, w.pulled_at AS won_at, w.pull_id AS won_pull_id
    FROM winners AS w
    JOIN reported AS r
        ON r.source = w.source AND r.account_id = w.account_id AND r.pull_id = w.data_pull_id
        AND r.source_date = w.source_date
),
adjust_latest AS (
    -- Adjust SKAN activity lines; a re-written file is read again and only its newest copy is kept
    SELECT
        r.*,
        coalesce(
            r.network_name IN (
                'Facebook Installs', 'Instagram Installs', 'Off-Facebook Installs',
                'Facebook Messenger Installs', 'Audience Network Installs'
            )
            OR r.fb_campaign_id IS NOT NULL OR r.fb_campaign_name IS NOT NULL,
            FALSE
        ) AS meta_attributed
    FROM raw.adjust__raw_activities AS r
    WHERE starts_with(r.activity_kind, 'sk_')
    QUALIFY r.pull_id = first_value(r.pull_id) OVER (
        PARTITION BY r.account_id, r.source_file ORDER BY r.pulled_at DESC, r.pull_id DESC
    )
),
adjust_fields AS (
    -- the sk_* placeholders are kept in extra_columns under the CSV header, {sk_x} or sk_x
    SELECT
        r.*,
        nullif(coalesce(
            json_extract_string(r.extra_columns, '$."{sk_version}"'),
            json_extract_string(r.extra_columns, '$."sk_version"')
        ), '') AS sk_version,
        nullif(coalesce(
            json_extract_string(r.extra_columns, '$."{sk_postback_sequence_index}"'),
            json_extract_string(r.extra_columns, '$."sk_postback_sequence_index"')
        ), '') AS sk_postback_sequence_index,
        nullif(coalesce(
            json_extract_string(r.extra_columns, '$."{sk_conversion_value}"'),
            json_extract_string(r.extra_columns, '$."sk_conversion_value"')
        ), '') AS sk_conversion_value,
        nullif(coalesce(
            json_extract_string(r.extra_columns, '$."{sk_coarse_conversion_value}"'),
            json_extract_string(r.extra_columns, '$."sk_coarse_conversion_value"')
        ), '') AS sk_coarse_conversion_value,
        nullif(coalesce(
            json_extract_string(r.extra_columns, '$."{sk_source_identifier}"'),
            json_extract_string(r.extra_columns, '$."sk_source_identifier"'),
            json_extract_string(r.extra_columns, '$."{sk_campaign_id}"'),
            json_extract_string(r.extra_columns, '$."sk_campaign_id"')
        ), '') AS sk_source_identifier,
        nullif(coalesce(
            json_extract_string(r.extra_columns, '$."{sk_source_app_id}"'),
            json_extract_string(r.extra_columns, '$."sk_source_app_id"')
        ), '') AS sk_source_app_id,
        nullif(coalesce(
            json_extract_string(r.extra_columns, '$."{sk_did_win}"'),
            json_extract_string(r.extra_columns, '$."sk_did_win"')
        ), '') AS sk_did_win,
        nullif(coalesce(
            json_extract_string(r.extra_columns, '$."{sk_redownload}"'),
            json_extract_string(r.extra_columns, '$."sk_redownload"')
        ), '') AS sk_redownload,
        nullif(coalesce(
            json_extract_string(r.extra_columns, '$."{sk_fidelity_type}"'),
            json_extract_string(r.extra_columns, '$."sk_fidelity_type"')
        ), '') AS sk_fidelity_type
    FROM adjust_latest AS r
),
adjust AS (
    SELECT
        r.source, r.account_id, r.source_date, r.source_tz,
        r.app_token AS app_id,
        CAST(NULL AS VARCHAR) AS campaign_id,
        CASE WHEN NOT r.meta_attributed THEN r.campaign_name END AS campaign_name,
        r.network_name AS media_source,
        upper(r.country) AS country,
        'arrival' AS date_basis,
        r.sk_version AS version,
        TRY_CAST(r.sk_postback_sequence_index AS BIGINT) AS postback_sequence,
        TRY_CAST(r.sk_conversion_value AS BIGINT) AS fine_value,
        CASE WHEN lower(r.sk_coarse_conversion_value) IN ('low', 'medium', 'high')
            THEN lower(r.sk_coarse_conversion_value) END AS coarse_value,
        r.sk_source_identifier AS source_identifier,
        r.sk_source_app_id AS source_app_id,
        TRY_CAST(r.sk_did_win AS BOOLEAN) AS winning,
        TRY_CAST(r.sk_redownload AS BOOLEAN) AS redownload,
        r.sk_fidelity_type AS fidelity_type,
        r.source_file || ':' || CAST(r.line_number AS VARCHAR) AS line_ref,
        r.activity_kind AS measure,
        CAST(1 AS DECIMAL(38, 9)) AS value_count,
        r.pulled_at AS won_at,
        r.pull_id AS won_pull_id
    FROM adjust_fields AS r
),
facts AS (
    SELECT * EXCLUDE (pull_id) FROM winning_rows
    UNION ALL BY NAME
    SELECT * FROM adjust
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
    f.source AS source,
    CASE WHEN f.source IN ('appsflyer', 'adjust', 'tenjin') THEN 'mmp' ELSE 'ad_network' END AS source_kind,
    f.account_id AS account_id,
    f.report AS report,
    f.app_id AS app_id,
    f.campaign_id AS campaign_id,
    f.campaign_name AS campaign_name,
    f.media_source AS media_source,
    f.country AS country,
    f.source_date AS source_date,
    f.source_tz AS source_tz,
    f.date_basis AS date_basis,
    'skan' AS framework,
    f.version AS version,
    f.postback_sequence AS postback_sequence,
    f.coarse_value AS coarse_value,
    f.fine_value AS fine_value,
    f.source_identifier AS source_identifier,
    f.sk_ad_network_id AS sk_ad_network_id,
    f.source_app_id AS source_app_id,
    f.winning AS winning,
    f.redownload AS redownload,
    CAST(NULL AS VARCHAR) AS conversion_type,
    f.fidelity_type AS fidelity_type,
    f.line_ref AS line_ref,
    f.measure AS measure,
    CAST(f.value_count AS DECIMAL(38, 9)) AS value_count,
    coalesce(l.project_id, p.project_id) AS project_id,
    f.won_at AS pulled_at,
    f.won_pull_id AS pull_id
FROM facts AS f
LEFT JOIN link.campaign_app AS l
    ON f.source IN ('google_ads', 'meta_ads') AND l.platform = f.source AND l.campaign_id = f.campaign_id
LEFT JOIN app_projects AS p ON p.source = f.source AND p.app_id = f.app_id
