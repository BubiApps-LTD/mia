-- SPDX-License-Identifier: AGPL-3.0-only
-- grain: one row per line of the newest Analytics Reports instance of a store app day
-- keys: source, account_id, store_app_ref, source_date, line_number
-- partition: source_date
-- App Store engagement (impressions, product page views, taps) exactly as Apple's "App Store Discovery and
-- Engagement Standard" report states it (C-04 Analytics Reports). Each DAILY instance is one pull whose
-- source_revision is its processingDate: per app and Date the instance with the newest processingDate wins
-- and replaces the day in full (replace_scope by account × app × day, V-02); instances are never summed and
-- a line the newer instance no longer has drops out. MIA adds and divides nothing (U-01). Apple's privacy
-- threshold and noise travel on every row (privacy_note, V-05). project_id comes from the store_app binding
-- of the app (U-09).
WITH reported AS (
    SELECT * FROM raw.app_store_connect__analytics_engagement_daily
),
pulls AS (
    -- every published instance pull; an unchanged pull reads its rows from data_pull_id (V-08)
    SELECT account_id, pull_id, data_pull_id, pulled_at, source_revision
    FROM raw.published_pulls
    WHERE source = 'app_store_connect' AND stream = 'analytics_engagement_daily'
),
covered AS (
    -- the app days an instance replaces: every app and Date it has lines for
    SELECT DISTINCT
        p.account_id, p.pull_id, p.data_pull_id, p.pulled_at, p.source_revision, r.app_id, r.source_date
    FROM pulls AS p
    JOIN reported AS r ON r.account_id = p.account_id AND r.pull_id = p.data_pull_id
),
winners AS (
    -- per app day the instance of the newest processingDate, then the newest pull
    SELECT *
    FROM covered
    QUALIFY row_number() OVER (
        PARTITION BY account_id, app_id, source_date
        ORDER BY source_revision DESC NULLS LAST, pulled_at DESC, pull_id DESC
    ) = 1
),
parsed AS (
    SELECT
        r.account_id,
        r.app_id,
        r.source_date,
        r.source_tz,
        r.line_number,
        r.processing_date,
        r.privacy_note,
        nullif(json_extract_string(r.fields_json, '$."Territory"'), '') AS territory,
        nullif(json_extract_string(r.fields_json, '$."Event"'), '') AS event,
        nullif(json_extract_string(r.fields_json, '$."Page Type"'), '') AS page_type,
        nullif(json_extract_string(r.fields_json, '$."Source Type"'), '') AS source_type,
        nullif(json_extract_string(r.fields_json, '$."Engagement Type"'), '') AS engagement_type,
        nullif(json_extract_string(r.fields_json, '$."Device"'), '') AS device,
        nullif(json_extract_string(r.fields_json, '$."Platform Version"'), '') AS platform_version,
        CAST(json_extract_string(r.fields_json, '$."Counts"') AS BIGINT) AS counts,
        CAST(nullif(json_extract_string(r.fields_json, '$."Unique Counts"'), '') AS BIGINT) AS unique_counts,
        w.pulled_at,
        w.pull_id
    FROM winners AS w
    JOIN reported AS r
        ON r.account_id = w.account_id AND r.pull_id = w.data_pull_id AND r.app_id = w.app_id
        AND r.source_date = w.source_date
),
app_projects AS (
    SELECT
        source,
        selector_value AS app_ref,
        CASE WHEN min(project_id) = max(project_id) THEN min(project_id) END AS project_id
    FROM core.project_bindings
    WHERE selector_type = 'store_app'
    GROUP BY source, selector_value
),
countries AS (
    -- every code of link.country_codes, two- and three-letter, with its alpha-2 (no code is in both columns):
    -- one equality lookup. An IN over both columns makes DuckDB 2.0.0 fail the whole build with an internal
    -- error ("dict-surviving cache") on a real report lake
    SELECT alpha2 AS code, alpha2 FROM link.country_codes
    UNION ALL
    SELECT alpha3 AS code, alpha2 FROM link.country_codes
)
SELECT
    'app_store_connect' AS source,
    l.account_id AS account_id,
    l.app_id AS store_app_ref,
    l.source_date AS source_date,
    l.source_tz AS source_tz,
    cc.alpha2 AS country,
    l.territory AS territory,
    l.event AS event,
    l.page_type AS page_type,
    l.source_type AS source_type,
    l.engagement_type AS engagement_type,
    l.device AS device,
    l.platform_version AS platform_version,
    l.counts AS counts,
    l.unique_counts AS unique_counts,
    l.line_number AS line_number,
    l.processing_date AS processing_date,
    l.privacy_note AS privacy_note,
    p.project_id AS project_id,
    l.pulled_at AS pulled_at,
    l.pull_id AS pull_id
FROM parsed AS l
LEFT JOIN app_projects AS p ON p.source = 'app_store_connect' AND p.app_ref = l.app_id
-- P15.23: country is Apple's Territory as ISO 3166-1 alpha-2 by exact lookup (V-07): a listed two-letter
-- code stays, a three-letter one (XKS for Kosovo included) maps to its alpha-2; an unlisted code gives NULL
LEFT JOIN countries AS cc ON cc.code = l.territory
