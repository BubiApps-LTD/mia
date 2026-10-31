-- SPDX-License-Identifier: AGPL-3.0-only
-- grain: one row per store app, source day, country and the dimensions the store reports
-- keys: source, account_id, store_app_ref, source_date, country, line_number
-- partition: source_date
-- Store install counts as each store reports them. App Store Connect reports first-time downloads and
-- redownloads; Google Play reports first-time users and install events (reinstalls included).
-- Day files (the demo feed) replace an account day (replace_scope by account day). C-04 Analytics Reports
-- ("App Downloads Standard") come one DAILY instance per pull with its processingDate as source_revision:
-- per app and Date the newest processingDate wins and replaces the app day in full; instances are never
-- summed (V-02). Their lines keep Apple's dimensions (download type, version, device, source) and Apple's
-- privacy caveat (V-05); only first-time downloads and redownloads are installs, updates and restores stay
-- in raw. C-05 Google Play report bucket files ("stats/installs/..._country.csv") come one object generation
-- per pull with source_revision "<object>@<generation>": per object the newest generation wins and replaces
-- the object's lines in full, even with no line left (V-02); Daily User Installs are first-time users and
-- Install events count reinstalls too. project_id comes from the store_app binding of the app (U-09).
WITH reported AS (
    SELECT
        source, account_id, app_ref, source_date, country, first_time_downloads AS first_time_installs,
        redownloads, CAST(NULL AS BIGINT) AS install_events, source_revision, pulled_at, pull_id
    FROM raw.app_store_connect__installs_daily
    UNION ALL BY NAME
    SELECT
        source, account_id, app_ref, source_date, country, daily_user_installs AS first_time_installs,
        CAST(NULL AS BIGINT) AS redownloads, install_events, source_revision, pulled_at, pull_id
    FROM raw.google_play__installs_daily
),
pulls AS (
    -- every published pull of the stream; an unchanged pull reads its rows from data_pull_id (V-08)
    SELECT source, account_id, pull_id, data_pull_id, pulled_at, source_revision, window_start, window_end
    FROM raw.published_pulls
    WHERE stream = 'installs_daily' AND source IN ('app_store_connect', 'google_play')
),
row_days AS (
    SELECT source, account_id, pull_id AS data_pull_id, source_date, max(source_revision) AS row_revision
    FROM reported
    GROUP BY source, account_id, pull_id, source_date
),
covered AS (
    -- the account days a pull replaces: every day of its window, rows or not (an empty scope), and every
    -- day it holds rows for
    SELECT
        source, account_id, pull_id,
        CAST(unnest(generate_series(window_start, window_end, INTERVAL 1 DAY)) AS DATE) AS source_date
    FROM pulls
    WHERE window_start IS NOT NULL AND window_end IS NOT NULL
    UNION
    SELECT p.source, p.account_id, p.pull_id, d.source_date
    FROM pulls AS p
    JOIN row_days AS d
        ON d.source = p.source AND d.account_id = p.account_id AND d.data_pull_id = p.data_pull_id
),
winners AS (
    -- per account day the pull of the newest source revision, then the newest pull (V-02)
    SELECT
        c.source, c.account_id, c.source_date, p.pull_id, p.data_pull_id, p.pulled_at,
        coalesce(p.source_revision, d.row_revision) AS source_revision
    FROM covered AS c
    JOIN pulls AS p ON p.source = c.source AND p.account_id = c.account_id AND p.pull_id = c.pull_id
    LEFT JOIN row_days AS d
        ON d.source = p.source AND d.account_id = p.account_id AND d.data_pull_id = p.data_pull_id
        AND d.source_date = c.source_date
    QUALIFY row_number() OVER (
        PARTITION BY c.source, c.account_id, c.source_date
        ORDER BY coalesce(p.source_revision, d.row_revision) DESC NULLS LAST, p.pulled_at DESC, p.pull_id DESC
    ) = 1
),
winning AS (
    SELECT
        r.source, r.account_id, r.app_ref, r.source_date, r.country, r.first_time_installs, r.redownloads,
        r.install_events,
        w.source_revision, w.pulled_at, w.pull_id
    FROM winners AS w
    JOIN reported AS r
        ON r.source = w.source AND r.account_id = w.account_id AND r.source_date = w.source_date
        AND r.pull_id = w.data_pull_id
),
analytics AS (
    SELECT * FROM raw.app_store_connect__analytics_downloads_daily
),
analytics_pulls AS (
    -- every published instance pull; an unchanged pull reads its rows from data_pull_id (V-08)
    SELECT account_id, pull_id, data_pull_id, pulled_at, source_revision
    FROM raw.published_pulls
    WHERE source = 'app_store_connect' AND stream = 'analytics_downloads_daily'
),
analytics_covered AS (
    -- the app days an instance replaces: every app and Date it has lines for
    SELECT DISTINCT
        p.account_id, p.pull_id, p.data_pull_id, p.pulled_at, p.source_revision, a.app_id, a.source_date
    FROM analytics_pulls AS p
    JOIN analytics AS a ON a.account_id = p.account_id AND a.pull_id = p.data_pull_id
),
analytics_winners AS (
    -- per app day the instance of the newest processingDate, then the newest pull
    SELECT *
    FROM analytics_covered
    QUALIFY row_number() OVER (
        PARTITION BY account_id, app_id, source_date
        ORDER BY source_revision DESC NULLS LAST, pulled_at DESC, pull_id DESC
    ) = 1
),
analytics_lines AS (
    SELECT
        a.account_id,
        a.app_id,
        a.source_date,
        a.source_tz,
        a.line_number,
        a.processing_date,
        a.privacy_note,
        nullif(json_extract_string(a.fields_json, '$."Territory"'), '') AS country,
        nullif(json_extract_string(a.fields_json, '$."Download Type"'), '') AS download_type,
        nullif(json_extract_string(a.fields_json, '$."App Version"'), '') AS app_version,
        nullif(json_extract_string(a.fields_json, '$."Device"'), '') AS device,
        nullif(json_extract_string(a.fields_json, '$."Platform Version"'), '') AS platform_version,
        nullif(json_extract_string(a.fields_json, '$."Source Type"'), '') AS source_type,
        nullif(json_extract_string(a.fields_json, '$."Source Info"'), '') AS source_info,
        nullif(json_extract_string(a.fields_json, '$."Page Type"'), '') AS page_type,
        CAST(json_extract_string(a.fields_json, '$."Counts"') AS BIGINT) AS counts,
        w.pulled_at,
        w.pull_id
    FROM analytics_winners AS w
    JOIN analytics AS a
        ON a.account_id = w.account_id AND a.pull_id = w.data_pull_id AND a.app_id = w.app_id
        AND a.source_date = w.source_date
),
play_pulls AS (
    -- every published bucket pull of the installs files; the object is the part of the revision before "@"
    SELECT
        account_id, pull_id, data_pull_id, pulled_at, source_revision,
        regexp_extract(source_revision, '^(.*)@[0-9]+$', 1) AS object_name
    FROM raw.published_pulls
    WHERE source = 'google_play' AND stream = 'stats_installs'
),
play_winners AS (
    -- per object the newest generation, then the newest pull
    SELECT *
    FROM play_pulls
    QUALIFY row_number() OVER (
        PARTITION BY account_id, object_name ORDER BY source_revision DESC, pulled_at DESC, pull_id DESC
    ) = 1
),
play_lines AS (
    SELECT
        b.account_id,
        b.package_name,
        b.source_date,
        b.source_tz,
        b.line_number,
        nullif(json_extract_string(b.fields_json, '$."Country"'), '') AS country,
        CAST(nullif(json_extract_string(b.fields_json, '$."Daily User Installs"'), '') AS BIGINT) AS daily_user_installs,
        CAST(nullif(json_extract_string(b.fields_json, '$."Install events"'), '') AS BIGINT) AS install_events,
        w.pulled_at,
        w.pull_id
    FROM play_winners AS w
    JOIN raw.google_play__stats_installs AS b
        ON b.account_id = w.account_id AND b.pull_id = w.data_pull_id AND b.object_name = w.object_name
    WHERE b.dimension = 'country'
),
installs AS (
    SELECT
        source, account_id, app_ref, source_date, CAST(NULL AS VARCHAR) AS source_tz, country,
        first_time_installs, redownloads, install_events,
        CAST(NULL AS VARCHAR) AS download_type, CAST(NULL AS VARCHAR) AS app_version,
        CAST(NULL AS VARCHAR) AS device, CAST(NULL AS VARCHAR) AS platform_version,
        CAST(NULL AS VARCHAR) AS source_type, CAST(NULL AS VARCHAR) AS source_info,
        CAST(NULL AS VARCHAR) AS page_type, CAST(NULL AS BIGINT) AS line_number,
        CAST(NULL AS DATE) AS processing_date, CAST(NULL AS VARCHAR) AS privacy_note, pulled_at, pull_id
    FROM winning
    UNION ALL BY NAME
    SELECT
        'app_store_connect' AS source, account_id, app_id AS app_ref, source_date, source_tz, country,
        CASE WHEN download_type = 'First-time download' THEN counts END AS first_time_installs,
        CASE WHEN download_type = 'Redownload' THEN counts END AS redownloads,
        CAST(NULL AS BIGINT) AS install_events,
        download_type, app_version, device, platform_version, source_type, source_info, page_type,
        line_number, processing_date, privacy_note, pulled_at, pull_id
    FROM analytics_lines
    WHERE download_type IN ('First-time download', 'Redownload')
    UNION ALL BY NAME
    SELECT
        'google_play' AS source, account_id, package_name AS app_ref, source_date, source_tz, country,
        daily_user_installs AS first_time_installs, CAST(NULL AS BIGINT) AS redownloads, install_events,
        CAST(NULL AS VARCHAR) AS download_type, CAST(NULL AS VARCHAR) AS app_version,
        CAST(NULL AS VARCHAR) AS device, CAST(NULL AS VARCHAR) AS platform_version,
        CAST(NULL AS VARCHAR) AS source_type, CAST(NULL AS VARCHAR) AS source_info,
        CAST(NULL AS VARCHAR) AS page_type, line_number, CAST(NULL AS DATE) AS processing_date,
        CAST(NULL AS VARCHAR) AS privacy_note, pulled_at, pull_id
    FROM play_lines
),
app_projects AS (
    SELECT
        source,
        selector_value AS app_ref,
        CASE WHEN min(project_id) = max(project_id) THEN min(project_id) END AS project_id
    FROM core.project_bindings
    WHERE selector_type = 'store_app'
    GROUP BY source, selector_value
)
SELECT
    w.source AS source,
    w.account_id AS account_id,
    w.app_ref AS store_app_ref,
    w.source_date AS source_date,
    w.source_tz AS source_tz,
    w.country AS country,
    w.first_time_installs AS first_time_installs,
    w.redownloads AS redownloads,
    w.install_events AS install_events,
    w.download_type AS download_type,
    w.app_version AS app_version,
    w.device AS device,
    w.platform_version AS platform_version,
    w.source_type AS source_type,
    w.source_info AS source_info,
    w.page_type AS page_type,
    w.line_number AS line_number,
    w.processing_date AS processing_date,
    w.privacy_note AS privacy_note,
    p.project_id AS project_id,
    w.pulled_at AS pulled_at,
    w.pull_id AS pull_id
FROM installs AS w
LEFT JOIN app_projects AS p ON p.source = w.source AND p.app_ref = w.app_ref
