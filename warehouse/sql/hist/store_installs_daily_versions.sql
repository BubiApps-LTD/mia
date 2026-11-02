-- SPDX-License-Identifier: AGPL-3.0-only
-- grain: one row per store app, source day, country and the dimensions the store reports, in every complete pull that held it
-- keys: source, account_id, store_app_ref, source_date, country, line_number, pull_id
-- partition: source_date
-- Every pull version of core.store_installs_daily (P7.15, V-02): the rows of every complete pull, the
-- replacement rule not applied. The model is core.store_installs_daily with each winner selection replayed in
-- pulled_at order under the core precedence: valid_from is the pulled_at at which a version became the one
-- core shows, valid_to the pulled_at at which the next winner replaced it ('infinity' while current; both
-- NULL for a version that never won). The open versions are core.store_installs_daily; retracted_at as in
-- mia.lake.replacement.resolve. project_id and other lookups (bindings, links) are today's, as in core.
-- Nothing is computed (U-01).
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
ranked AS (
    SELECT
        c.source, c.account_id, c.source_date, p.pull_id, p.data_pull_id, p.pulled_at,
        coalesce(p.source_revision, d.row_revision) AS source_revision,
        struct_pack(
            has_revision := coalesce(p.source_revision, d.row_revision) IS NOT NULL,
            revision := coalesce(p.source_revision, d.row_revision, ''),
            pulled_at := p.pulled_at,
            pull_id := p.pull_id
        ) AS precedence
    FROM covered AS c
    JOIN pulls AS p ON p.source = c.source AND p.account_id = c.account_id AND p.pull_id = c.pull_id
    LEFT JOIN row_days AS d
        ON d.source = p.source AND d.account_id = p.account_id AND d.data_pull_id = p.data_pull_id
        AND d.source_date = c.source_date
),
wins AS (
    -- in pulled_at order: a pull wins its account day when it outranks every earlier pull of it (V-02)
    SELECT
        source, account_id, source_date, pull_id,
        pulled_at AS valid_from,
        coalesce(
            lead(pulled_at) OVER (PARTITION BY source, account_id, source_date ORDER BY pulled_at, pull_id),
            CAST('infinity' AS TIMESTAMPTZ)
        ) AS valid_to
    FROM (
        SELECT
            *,
            max(precedence) OVER (
                PARTITION BY source, account_id, source_date ORDER BY pulled_at, pull_id
                ROWS BETWEEN UNBOUNDED PRECEDING AND 1 PRECEDING
            ) AS earlier_best
        FROM ranked
    )
    WHERE earlier_best IS NULL OR precedence > earlier_best
),
replayed AS (
    SELECT k.* EXCLUDE (precedence), w.valid_from, w.valid_to
    FROM ranked AS k
    LEFT JOIN wins AS w
        ON w.source = k.source AND w.account_id = k.account_id AND w.source_date = k.source_date
        AND w.pull_id = k.pull_id
),
winning AS (
    SELECT
        r.source, r.account_id, r.app_ref, r.source_date, r.country, r.first_time_installs, r.redownloads,
        r.install_events,
        w.source_revision, w.pulled_at, w.pull_id, w.valid_from, w.valid_to
    FROM replayed AS w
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
analytics_replayed_ranked AS (
    SELECT
        *,
        struct_pack(
            has_revision := source_revision IS NOT NULL,
            revision := coalesce(source_revision, ''),
            pulled_at := pulled_at,
            pull_id := pull_id
        ) AS precedence
    FROM analytics_covered
),
analytics_replayed_wins AS (
    -- in pulled_at order: a pull wins when it outranks every earlier pull of its unit (the core precedence)
    SELECT
        account_id, app_id, source_date, pull_id,
        pulled_at AS valid_from,
        coalesce(
            lead(pulled_at) OVER (
                PARTITION BY account_id, app_id, source_date ORDER BY pulled_at, pull_id
            ),
            CAST('infinity' AS TIMESTAMPTZ)
        ) AS valid_to
    FROM (
        SELECT
            *,
            max(precedence) OVER (
                PARTITION BY account_id, app_id, source_date ORDER BY pulled_at, pull_id
                ROWS BETWEEN UNBOUNDED PRECEDING AND 1 PRECEDING
            ) AS earlier_best
        FROM analytics_replayed_ranked
    )
    WHERE earlier_best IS NULL OR precedence > earlier_best
),
analytics_replayed AS (
    -- every pull of a unit; valid_from/valid_to NULL for one that never won
    SELECT a.* EXCLUDE (precedence), w.valid_from, w.valid_to
    FROM analytics_replayed_ranked AS a
    LEFT JOIN analytics_replayed_wins AS w
        ON w.account_id = a.account_id
        AND w.app_id = a.app_id
        AND w.source_date = a.source_date
        AND w.pull_id = a.pull_id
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
        w.pull_id,
        w.valid_from,
        w.valid_to
    FROM analytics_replayed AS w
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
play_replayed_ranked AS (
    SELECT
        *,
        struct_pack(
            has_revision := source_revision IS NOT NULL,
            revision := coalesce(source_revision, ''),
            pulled_at := pulled_at,
            pull_id := pull_id
        ) AS precedence
    FROM play_pulls
),
play_replayed_wins AS (
    -- in pulled_at order: a pull wins when it outranks every earlier pull of its unit (the core precedence)
    SELECT
        account_id, object_name, pull_id,
        pulled_at AS valid_from,
        coalesce(
            lead(pulled_at) OVER (
                PARTITION BY account_id, object_name ORDER BY pulled_at, pull_id
            ),
            CAST('infinity' AS TIMESTAMPTZ)
        ) AS valid_to
    FROM (
        SELECT
            *,
            max(precedence) OVER (
                PARTITION BY account_id, object_name ORDER BY pulled_at, pull_id
                ROWS BETWEEN UNBOUNDED PRECEDING AND 1 PRECEDING
            ) AS earlier_best
        FROM play_replayed_ranked
    )
    WHERE earlier_best IS NULL OR precedence > earlier_best
),
play_replayed AS (
    -- every pull of a unit; valid_from/valid_to NULL for one that never won
    SELECT a.* EXCLUDE (precedence), w.valid_from, w.valid_to
    FROM play_replayed_ranked AS a
    LEFT JOIN play_replayed_wins AS w
        ON w.account_id = a.account_id
        AND w.object_name = a.object_name
        AND w.pull_id = a.pull_id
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
        w.pull_id,
        w.valid_from,
        w.valid_to
    FROM play_replayed AS w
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
        CAST(NULL AS DATE) AS processing_date, CAST(NULL AS VARCHAR) AS privacy_note, pulled_at, pull_id,
        valid_from, valid_to
    FROM winning
    UNION ALL BY NAME
    SELECT
        'app_store_connect' AS source, account_id, app_id AS app_ref, source_date, source_tz, country,
        CASE WHEN download_type = 'First-time download' THEN counts END AS first_time_installs,
        CASE WHEN download_type = 'Redownload' THEN counts END AS redownloads,
        CAST(NULL AS BIGINT) AS install_events,
        download_type, app_version, device, platform_version, source_type, source_info, page_type,
        line_number, processing_date, privacy_note, pulled_at, pull_id, valid_from, valid_to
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
        CAST(NULL AS VARCHAR) AS privacy_note, pulled_at, pull_id,
        valid_from, valid_to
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
),
versioned AS (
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
        w.pull_id AS pull_id,
        w.valid_from AS valid_from,
        w.valid_to AS valid_to
    FROM installs AS w
    LEFT JOIN app_projects AS p ON p.source = w.source AND p.app_ref = w.app_ref
),
keyed AS (
    -- per key (the core keys): is it still in core, and when did the last version that held it there end
    SELECT
        v.*,
        coalesce(bool_or(v.valid_to = CAST('infinity' AS TIMESTAMPTZ)) OVER (PARTITION BY 
            v.source, v.account_id, v.store_app_ref, v.source_date, v.country, v.line_number
        ), false)
            AS key_current,
        max(v.valid_to) OVER (PARTITION BY 
            v.source, v.account_id, v.store_app_ref, v.source_date, v.country, v.line_number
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
            k.source, k.account_id, k.store_app_ref, k.source_date, k.source_tz, k.country,
            k.first_time_installs, k.redownloads, k.install_events, k.download_type, k.app_version,
            k.device, k.platform_version, k.source_type, k.source_info, k.page_type, k.line_number,
            k.processing_date, k.privacy_note, k.project_id
        ) END AS retracted_at
    FROM keyed AS k
)
SELECT
    r.source AS source,
    r.account_id AS account_id,
    r.store_app_ref AS store_app_ref,
    r.source_date AS source_date,
    r.source_tz AS source_tz,
    r.country AS country,
    r.first_time_installs AS first_time_installs,
    r.redownloads AS redownloads,
    r.install_events AS install_events,
    r.download_type AS download_type,
    r.app_version AS app_version,
    r.device AS device,
    r.platform_version AS platform_version,
    r.source_type AS source_type,
    r.source_info AS source_info,
    r.page_type AS page_type,
    r.line_number AS line_number,
    r.processing_date AS processing_date,
    r.privacy_note AS privacy_note,
    r.project_id AS project_id,
    r.pulled_at AS pulled_at,
    r.pull_id AS pull_id,
    r.valid_from AS valid_from,
    r.valid_to AS valid_to,
    r.retracted_at AS retracted_at
FROM retracted AS r
-- stored by (valid_to, source_date) so zone maps skip superseded versions for a recent as_of (ADR-0026)
ORDER BY valid_to, source_date
