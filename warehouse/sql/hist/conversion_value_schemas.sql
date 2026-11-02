-- SPDX-License-Identifier: AGPL-3.0-only
-- grain: one row per app data stream, schema version, postback window and conversion value entry
-- keys: source, property_id, data_stream_id, schema_version, postback_window, value_index
-- SKAdNetwork conversion value schemas with their validity range (P6.08): what a fine or coarse value meant
-- on a given day. Source today: GA4 (C-06) skan_cv_schemas, one Admin API snapshot per property and day of
-- every iOS app data stream's schema. A version is a run of snapshots with the same content for one data
-- stream: valid_from is the pulled_at of the first snapshot that showed it, valid_to the pulled_at of the
-- first snapshot that showed something else (a changed schema or none), 'infinity' while it is current.
-- GA4 keeps no schema history, so a change between two snapshots is dated at the later one. An unchanged
-- snapshot reads its rows from data_pull_id (V-08); an empty snapshot ends the stream's current version.
-- project_id comes from the ga4_property binding of the property (U-09). Nothing is computed (U-01).
WITH pulls AS (
    SELECT account_id AS property_id, pull_id, data_pull_id, pulled_at
    FROM raw.published_pulls
    WHERE source = 'ga4' AND stream = 'skan_cv_schemas'
),
entries AS (
    SELECT * FROM raw.ga4__skan_cv_schemas
),
units AS (
    SELECT DISTINCT account_id AS property_id, data_stream_id FROM entries
),
contents AS (
    -- the content of every snapshot for every data stream the property ever had a schema for
    SELECT
        p.property_id, u.data_stream_id, p.pull_id, p.data_pull_id, p.pulled_at,
        coalesce((
            SELECT md5(string_agg(
                to_json(struct_pack(
                    e.bundle_id, e.schema_name, e.apply_conversion_values, e.postback_window,
                    e.window_settings_enabled, e.value_index, e.display_name, e.fine_value, e.coarse_value,
                    e.lock_enabled, e.event_mappings
                ))::VARCHAR, '|' ORDER BY e.postback_window, e.value_index
            ))
            FROM entries AS e
            WHERE e.account_id = p.property_id AND e.pull_id = p.data_pull_id
                AND e.data_stream_id = u.data_stream_id
        ), '') AS content
    FROM pulls AS p
    JOIN units AS u ON u.property_id = p.property_id
),
starts AS (
    SELECT
        *,
        CASE WHEN content IS DISTINCT FROM lag(content) OVER (
            PARTITION BY property_id, data_stream_id ORDER BY pulled_at, pull_id
        ) THEN 1 ELSE 0 END AS is_start
    FROM contents
),
islands AS (
    SELECT
        *,
        sum(is_start) OVER (
            PARTITION BY property_id, data_stream_id ORDER BY pulled_at, pull_id ROWS UNBOUNDED PRECEDING
        ) AS island
    FROM starts
),
versions AS (
    SELECT
        property_id, data_stream_id, island, content,
        arg_min(data_pull_id, pulled_at) AS data_pull_id,
        arg_min(pull_id, pulled_at) AS first_pull_id,
        min(pulled_at) AS valid_from
    FROM islands
    GROUP BY property_id, data_stream_id, island, content
),
bounded AS (
    SELECT
        *,
        coalesce(
            lead(valid_from) OVER (PARTITION BY property_id, data_stream_id ORDER BY island),
            CAST('infinity' AS TIMESTAMPTZ)
        ) AS valid_to
    FROM versions
),
numbered AS (
    SELECT
        *,
        row_number() OVER (PARTITION BY property_id, data_stream_id ORDER BY island) AS schema_version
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
)
SELECT
    'ga4' AS source,
    v.property_id AS property_id,
    v.data_stream_id AS data_stream_id,
    e.bundle_id AS bundle_id,
    CAST(v.schema_version AS BIGINT) AS schema_version,
    v.valid_from AS valid_from,
    v.valid_to AS valid_to,
    e.schema_name AS schema_name,
    e.apply_conversion_values AS apply_conversion_values,
    CAST(e.postback_window AS BIGINT) AS postback_window,
    e.window_settings_enabled AS window_settings_enabled,
    CAST(e.value_index AS BIGINT) AS value_index,
    e.display_name AS display_name,
    e.fine_value AS fine_value,
    e.coarse_value AS coarse_value,
    e.lock_enabled AS lock_enabled,
    e.event_mappings AS event_mappings,
    p.project_id AS project_id,
    v.valid_from AS pulled_at,
    v.first_pull_id AS pull_id
FROM numbered AS v
JOIN entries AS e
    ON e.account_id = v.property_id AND e.pull_id = v.data_pull_id AND e.data_stream_id = v.data_stream_id
LEFT JOIN property_projects AS p ON p.property_id = v.property_id
