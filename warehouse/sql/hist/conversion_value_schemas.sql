-- SPDX-License-Identifier: AGPL-3.0-only
-- grain: one row per source, schema unit, schema version, postback window and conversion value entry
-- keys: source, property_id, data_stream_id, app_id, schema_version, postback_window, value_index
-- SKAdNetwork conversion value schemas with their validity range: what a fine or coarse value meant on a
-- given day. Sources:
-- ga4 (C-06) skan_cv_schemas (P6.08): one Admin API snapshot per property and day of every iOS app data
--   stream's schema; the unit is the data stream.
-- appsflyer (C-14) cv_schema (P6.11): one snapshot per iOS app and day of the schema the CV schema API
--   answers now; the unit is the app, value_index the CSV line, display_name the line's event, every other
--   column in source_fields.
-- For both, a version is a run of snapshots with the same content for one unit: valid_from is the pulled_at
-- of the first snapshot that showed it, valid_to the pulled_at of the first snapshot that showed something
-- else (a changed schema or none), 'infinity' while it is current. Neither source keeps schema history, so a
-- change between two snapshots is dated at the later one. An unchanged snapshot reads its rows from
-- data_pull_id (V-08); an empty snapshot ends the unit's current version.
-- user (P6.11): versions the user entered in the panel (core.user_cv_schemas); a version holds from its
--   valid_from until the app's next entered version.
-- project_id: ga4 from the ga4_property binding, appsflyer from the mmp_app binding (a manual binding
-- overrides automatic ones; several projects give none, U-09), user from the project it was entered in.
-- Nothing is computed (U-01).
WITH pulls AS (
    SELECT 'ga4' AS source, account_id, pull_id, data_pull_id, pulled_at
    FROM raw.published_pulls
    WHERE source = 'ga4' AND stream = 'skan_cv_schemas'
    UNION ALL
    SELECT 'appsflyer' AS source, account_id, pull_id, data_pull_id, pulled_at
    FROM raw.published_pulls
    WHERE source = 'appsflyer' AND stream = 'cv_schema'
),
entries AS (
    SELECT
        'ga4' AS source, account_id, pull_id,
        data_stream_id AS unit_id,
        property_id,
        data_stream_id,
        CAST(NULL AS VARCHAR) AS app_id,
        bundle_id,
        schema_name,
        apply_conversion_values,
        CAST(postback_window AS BIGINT) AS postback_window,
        window_settings_enabled,
        CAST(value_index AS BIGINT) AS value_index,
        display_name,
        fine_value,
        coarse_value,
        lock_enabled,
        event_mappings,
        CAST(NULL AS VARCHAR) AS source_fields
    FROM raw.ga4__skan_cv_schemas
    UNION ALL BY NAME
    SELECT
        'appsflyer' AS source, account_id, pull_id,
        app_id AS unit_id,
        CAST(NULL AS VARCHAR) AS property_id,
        CAST(NULL AS VARCHAR) AS data_stream_id,
        app_id,
        CAST(NULL AS VARCHAR) AS bundle_id,
        CAST(NULL AS VARCHAR) AS schema_name,
        CAST(NULL AS BOOLEAN) AS apply_conversion_values,
        TRY_CAST(postback_window AS BIGINT) AS postback_window,
        CAST(NULL AS BOOLEAN) AS window_settings_enabled,
        CAST(line_number AS BIGINT) AS value_index,
        event_name AS display_name,
        fine_value,
        coarse_value,
        CAST(NULL AS BOOLEAN) AS lock_enabled,
        CAST(NULL AS VARCHAR) AS event_mappings,
        extra_columns AS source_fields
    FROM raw.appsflyer__cv_schema
),
units AS (
    SELECT DISTINCT source, account_id, unit_id FROM entries
),
contents AS (
    -- the content of every snapshot for every unit the account ever had a schema for
    SELECT
        p.source, p.account_id, u.unit_id, p.pull_id, p.data_pull_id, p.pulled_at,
        coalesce((
            SELECT md5(string_agg(
                to_json(struct_pack(
                    e.bundle_id, e.schema_name, e.apply_conversion_values, e.postback_window,
                    e.window_settings_enabled, e.value_index, e.display_name, e.fine_value, e.coarse_value,
                    e.lock_enabled, e.event_mappings, e.source_fields
                ))::VARCHAR, '|' ORDER BY e.postback_window, e.value_index
            ))
            FROM entries AS e
            WHERE e.source = p.source AND e.account_id = p.account_id AND e.pull_id = p.data_pull_id
                AND e.unit_id = u.unit_id
        ), '') AS content
    FROM pulls AS p
    JOIN units AS u ON u.source = p.source AND u.account_id = p.account_id
),
starts AS (
    SELECT
        *,
        CASE WHEN content IS DISTINCT FROM lag(content) OVER (
            PARTITION BY source, account_id, unit_id ORDER BY pulled_at, pull_id
        ) THEN 1 ELSE 0 END AS is_start
    FROM contents
),
islands AS (
    SELECT
        *,
        sum(is_start) OVER (
            PARTITION BY source, account_id, unit_id ORDER BY pulled_at, pull_id ROWS UNBOUNDED PRECEDING
        ) AS island
    FROM starts
),
versions AS (
    SELECT
        source, account_id, unit_id, island, content,
        arg_min(data_pull_id, pulled_at) AS data_pull_id,
        arg_min(pull_id, pulled_at) AS first_pull_id,
        min(pulled_at) AS valid_from
    FROM islands
    GROUP BY source, account_id, unit_id, island, content
),
bounded AS (
    SELECT
        *,
        coalesce(
            lead(valid_from) OVER (PARTITION BY source, account_id, unit_id ORDER BY island),
            CAST('infinity' AS TIMESTAMPTZ)
        ) AS valid_to
    FROM versions
),
numbered AS (
    SELECT
        *,
        row_number() OVER (PARTITION BY source, account_id, unit_id ORDER BY island) AS schema_version
    FROM bounded
    WHERE content <> ''
),
property_projects AS (
    SELECT
        selector_value AS property_id,
        CASE WHEN min(project_id) = max(project_id) THEN min(project_id) END AS project_id
    FROM core.project_bindings
    WHERE source = 'ga4' AND selector_type = 'ga4_property'
    GROUP BY selector_value
),
app_projects AS (
    SELECT
        app_id,
        CASE WHEN min(project_id) = max(project_id) THEN min(project_id) END AS project_id
    FROM (
        SELECT selector_value AS app_id, project_id
        FROM core.project_bindings
        WHERE source = 'appsflyer' AND selector_type = 'mmp_app'
        QUALIFY (CASE WHEN method = 'manual' THEN 0 ELSE 1 END) = min(
            CASE WHEN method = 'manual' THEN 0 ELSE 1 END
        ) OVER (PARTITION BY selector_value)
    )
    GROUP BY app_id
),
snapshot_rows AS (
    SELECT
        v.source AS source,
        e.property_id AS property_id,
        e.data_stream_id AS data_stream_id,
        e.app_id AS app_id,
        e.bundle_id AS bundle_id,
        CAST(v.schema_version AS BIGINT) AS schema_version,
        v.valid_from AS valid_from,
        v.valid_to AS valid_to,
        e.schema_name AS schema_name,
        e.apply_conversion_values AS apply_conversion_values,
        e.postback_window AS postback_window,
        e.window_settings_enabled AS window_settings_enabled,
        e.value_index AS value_index,
        e.display_name AS display_name,
        e.fine_value AS fine_value,
        e.coarse_value AS coarse_value,
        e.lock_enabled AS lock_enabled,
        e.event_mappings AS event_mappings,
        e.source_fields AS source_fields,
        CASE v.source WHEN 'ga4' THEN pp.project_id ELSE ap.project_id END AS project_id,
        v.valid_from AS pulled_at,
        v.first_pull_id AS pull_id
    FROM numbered AS v
    JOIN entries AS e
        ON e.source = v.source AND e.account_id = v.account_id AND e.pull_id = v.data_pull_id
        AND e.unit_id = v.unit_id
    LEFT JOIN property_projects AS pp ON v.source = 'ga4' AND pp.property_id = e.property_id
    LEFT JOIN app_projects AS ap ON v.source = 'appsflyer' AND ap.app_id = e.app_id
),
user_versions AS (
    SELECT
        *,
        row_number() OVER (PARTITION BY app_id ORDER BY valid_from) AS schema_version,
        coalesce(
            lead(valid_from) OVER (PARTITION BY app_id ORDER BY valid_from),
            CAST('infinity' AS TIMESTAMPTZ)
        ) AS valid_to
    FROM (SELECT DISTINCT schema_id, project_id, app_id, valid_from, note, created_at FROM core.user_cv_schemas)
),
user_rows AS (
    SELECT
        'user' AS source,
        CAST(NULL AS VARCHAR) AS property_id,
        CAST(NULL AS VARCHAR) AS data_stream_id,
        v.app_id AS app_id,
        a.bundle_id AS bundle_id,
        CAST(v.schema_version AS BIGINT) AS schema_version,
        v.valid_from AS valid_from,
        v.valid_to AS valid_to,
        v.note AS schema_name,
        CAST(NULL AS BOOLEAN) AS apply_conversion_values,
        e.postback_window AS postback_window,
        CAST(NULL AS BOOLEAN) AS window_settings_enabled,
        e.entry_index AS value_index,
        e.meaning AS display_name,
        e.fine_value AS fine_value,
        e.coarse_value AS coarse_value,
        CAST(NULL AS BOOLEAN) AS lock_enabled,
        CAST(NULL AS VARCHAR) AS event_mappings,
        CAST(NULL AS VARCHAR) AS source_fields,
        v.project_id AS project_id,
        v.created_at AS pulled_at,
        v.schema_id AS pull_id
    FROM user_versions AS v
    JOIN core.user_cv_schemas AS e ON e.schema_id = v.schema_id
    LEFT JOIN core.apps AS a ON a.app_id = v.app_id
)
SELECT
    source, property_id, data_stream_id, app_id, bundle_id, schema_version, valid_from, valid_to,
    schema_name, apply_conversion_values, postback_window, window_settings_enabled, value_index,
    display_name, fine_value, coarse_value, lock_enabled, event_mappings, source_fields, project_id,
    pulled_at, pull_id
FROM snapshot_rows
UNION ALL BY NAME
SELECT
    source, property_id, data_stream_id, app_id, bundle_id, schema_version, valid_from, valid_to,
    schema_name, apply_conversion_values, postback_window, window_settings_enabled, value_index,
    display_name, fine_value, coarse_value, lock_enabled, event_mappings, source_fields, project_id,
    pulled_at, pull_id
FROM user_rows
