-- SPDX-License-Identifier: AGPL-3.0-only
-- grain: one row per source, account, campaign, source day, postback and measure as the source reports it, in every complete pull that held it
-- keys: source, account_id, report, campaign_id, campaign_name, media_source, source_date, postback_sequence, fine_value, coarse_value, source_identifier, sk_ad_network_id, source_app_id, winning, redownload, fidelity_type, line_ref, measure, pull_id
-- partition: source_date
-- Every pull version of core.ad_apple_attribution_daily (P7.15, V-02): the rows of every complete pull, the
-- replacement rule not applied. The model is core.ad_apple_attribution_daily with each winner selection
-- replayed in pulled_at order under the core precedence: valid_from is the pulled_at at which a version
-- became the one core shows, valid_to the pulled_at at which the next winner replaced it ('infinity' while
-- current; both NULL for a version that never won). The open versions are core.ad_apple_attribution_daily;
-- retracted_at as in mia.lake.replacement.resolve. project_id and other lookups (bindings, links) are
-- today's, as in core. Nothing is computed (U-01).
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
replayed_ranked AS (
    SELECT
        *,
        struct_pack(
            has_revision := source_revision IS NOT NULL,
            revision := coalesce(source_revision, ''),
            pulled_at := pulled_at,
            pull_id := pull_id
        ) AS precedence
    FROM covered
),
replayed_wins AS (
    -- in pulled_at order: a pull wins when it outranks every earlier pull of its unit (the core precedence)
    SELECT
        source, stream, account_id, source_date, pull_id,
        pulled_at AS valid_from,
        coalesce(
            lead(pulled_at) OVER (
                PARTITION BY source, stream, account_id, source_date ORDER BY pulled_at, pull_id
            ),
            CAST('infinity' AS TIMESTAMPTZ)
        ) AS valid_to
    FROM (
        SELECT
            *,
            max(precedence) OVER (
                PARTITION BY source, stream, account_id, source_date ORDER BY pulled_at, pull_id
                ROWS BETWEEN UNBOUNDED PRECEDING AND 1 PRECEDING
            ) AS earlier_best
        FROM replayed_ranked
    )
    WHERE earlier_best IS NULL OR precedence > earlier_best
),
replayed AS (
    -- every pull of a unit; valid_from/valid_to NULL for one that never won
    SELECT a.* EXCLUDE (precedence), w.valid_from, w.valid_to
    FROM replayed_ranked AS a
    LEFT JOIN replayed_wins AS w
        ON w.source = a.source AND w.stream = a.stream AND w.account_id = a.account_id
        AND w.source_date = a.source_date AND w.pull_id = a.pull_id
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
    SELECT r.*, w.pulled_at AS won_at, w.pull_id AS won_pull_id, w.valid_from, w.valid_to
    FROM replayed AS w
    JOIN reported AS r
        ON r.source = w.source AND r.account_id = w.account_id AND r.pull_id = w.data_pull_id
        AND r.source_date = w.source_date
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
        WHERE starts_with(activity_kind, 'sk_')
    )
),
adjust_latest AS (
    -- Adjust SKAN activity lines; a re-written file is read again and each copy holds until the next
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
    WHERE starts_with(r.activity_kind, 'sk_')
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
        r.pull_id AS won_pull_id,
        r.valid_from,
        r.valid_to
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
),
versioned AS (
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
        f.won_pull_id AS pull_id,
        f.valid_from AS valid_from,
        f.valid_to AS valid_to
    FROM facts AS f
    LEFT JOIN link.campaign_app AS l
        ON f.source IN ('google_ads', 'meta_ads') AND l.platform = f.source AND l.campaign_id = f.campaign_id
    LEFT JOIN app_projects AS p ON p.source = f.source AND p.app_id = f.app_id
),
keyed AS (
    -- per key (the core keys): is it still in core, and when did the last version that held it there end
    SELECT
        v.*,
        coalesce(bool_or(v.valid_to = CAST('infinity' AS TIMESTAMPTZ)) OVER (PARTITION BY 
            v.source, v.account_id, v.report, v.campaign_id, v.campaign_name, v.media_source, v.source_date,
            v.postback_sequence, v.fine_value, v.coarse_value, v.source_identifier, v.sk_ad_network_id,
            v.source_app_id, v.winning, v.redownload, v.fidelity_type, v.line_ref, v.measure
        ), false)
            AS key_current,
        max(v.valid_to) OVER (PARTITION BY 
            v.source, v.account_id, v.report, v.campaign_id, v.campaign_name, v.media_source, v.source_date,
            v.postback_sequence, v.fine_value, v.coarse_value, v.source_identifier, v.sk_ad_network_id,
            v.source_app_id, v.winning, v.redownload, v.fidelity_type, v.line_ref, v.measure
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
            k.source, k.source_kind, k.report, k.account_id, k.app_id, k.campaign_id, k.campaign_name,
            k.media_source, k.country, k.source_date, k.source_tz, k.date_basis, k.framework, k.version,
            k.postback_sequence, k.coarse_value, k.fine_value, k.source_identifier, k.sk_ad_network_id,
            k.source_app_id, k.winning, k.redownload, k.conversion_type, k.fidelity_type, k.line_ref,
            k.measure, k.value_count, k.project_id
        ) END AS retracted_at
    FROM keyed AS k
)
SELECT
    r.source AS source,
    r.source_kind AS source_kind,
    r.report AS report,
    r.account_id AS account_id,
    r.app_id AS app_id,
    r.campaign_id AS campaign_id,
    r.campaign_name AS campaign_name,
    r.media_source AS media_source,
    r.country AS country,
    r.source_date AS source_date,
    r.source_tz AS source_tz,
    r.date_basis AS date_basis,
    r.framework AS framework,
    r.version AS version,
    r.postback_sequence AS postback_sequence,
    r.coarse_value AS coarse_value,
    r.fine_value AS fine_value,
    r.source_identifier AS source_identifier,
    r.sk_ad_network_id AS sk_ad_network_id,
    r.source_app_id AS source_app_id,
    r.winning AS winning,
    r.redownload AS redownload,
    r.conversion_type AS conversion_type,
    r.fidelity_type AS fidelity_type,
    r.line_ref AS line_ref,
    r.measure AS measure,
    r.value_count AS value_count,
    r.project_id AS project_id,
    r.pulled_at AS pulled_at,
    r.pull_id AS pull_id,
    r.valid_from AS valid_from,
    r.valid_to AS valid_to,
    r.retracted_at AS retracted_at
FROM retracted AS r
-- stored by (valid_to, source_date) so zone maps skip superseded versions for a recent as_of (ADR-0026)
ORDER BY valid_to, source_date
