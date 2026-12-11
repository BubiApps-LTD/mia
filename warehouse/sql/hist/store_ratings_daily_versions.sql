-- SPDX-License-Identifier: AGPL-3.0-only
-- grain: one row per store app, source day, rating file breakdown, breakdown value and line, in every complete pull that held it
-- keys: source, account_id, store_app_ref, source_date, dimension, dimension_value, line_number, pull_id
-- partition: source_date
-- Every pull version of core.store_ratings_daily (P14.20, V-02): the lines of every published rating file
-- generation, the replacement rule not applied. Per report file (object) a pull wins when it outranks every
-- earlier pull of that object in pulled_at order (the core precedence: newest generation, then pull time,
-- then pull id): valid_from is the pulled_at at which a version became the one core shows, valid_to the
-- pulled_at of the next winner ('infinity' while current; both NULL for a version that never won). The open
-- versions are core.store_ratings_daily; retracted_at as in mia.lake.replacement.resolve. project_id is
-- today's, as in core. Values are cast as in core (Google's no-value 0 averages are NULL, ADR-0055).
-- Nothing is computed (U-01).
WITH pulls AS (
    -- every published bucket pull of the rating files; the object is the part of the revision before "@"
    SELECT
        account_id, pull_id, data_pull_id, pulled_at, source_revision,
        regexp_extract(source_revision, '^(.*)@[0-9]+$', 1) AS object_name
    FROM raw.published_pulls
    WHERE source = 'google_play' AND stream = 'stats_ratings'
),
ranked AS (
    SELECT
        *,
        struct_pack(
            has_revision := source_revision IS NOT NULL,
            revision := coalesce(source_revision, ''),
            pulled_at := pulled_at,
            pull_id := pull_id
        ) AS precedence
    FROM pulls
),
wins AS (
    -- in pulled_at order: a pull wins when it outranks every earlier pull of its object (the core precedence)
    SELECT
        account_id, object_name, pull_id,
        pulled_at AS valid_from,
        coalesce(
            lead(pulled_at) OVER (PARTITION BY account_id, object_name ORDER BY pulled_at, pull_id),
            CAST('infinity' AS TIMESTAMPTZ)
        ) AS valid_to
    FROM (
        SELECT
            *,
            max(precedence) OVER (
                PARTITION BY account_id, object_name ORDER BY pulled_at, pull_id
                ROWS BETWEEN UNBOUNDED PRECEDING AND 1 PRECEDING
            ) AS earlier_best
        FROM ranked
    )
    WHERE earlier_best IS NULL OR precedence > earlier_best
),
replayed AS (
    -- every pull of an object; valid_from/valid_to NULL for one that never won
    SELECT k.* EXCLUDE (precedence), w.valid_from, w.valid_to
    FROM ranked AS k
    LEFT JOIN wins AS w
        ON w.account_id = k.account_id AND w.object_name = k.object_name AND w.pull_id = k.pull_id
),
lines AS (
    SELECT
        b.account_id,
        b.package_name,
        b.source_date,
        b.source_tz,
        b.dimension,
        b.line_number,
        nullif(json_extract_string(b.fields_json, '$."Country"'), '') AS country,
        nullif(json_extract_string(b.fields_json, '$."Device"'), '') AS device,
        nullif(json_extract_string(b.fields_json, '$."Carrier"'), '') AS carrier,
        nullif(json_extract_string(b.fields_json, '$."Language"'), '') AS language,
        nullif(json_extract_string(b.fields_json, '$."Android OS Version"'), '') AS os_version,
        nullif(json_extract_string(b.fields_json, '$."App Version Code"'), '') AS app_version,
        nullif(json_extract_string(b.fields_json, '$."Daily Average Rating"'), '') AS daily_average_rating,
        nullif(json_extract_string(b.fields_json, '$."Total Average Rating"'), '') AS total_average_rating,
        w.pulled_at,
        w.pull_id,
        w.valid_from,
        w.valid_to
    FROM replayed AS w
    JOIN raw.google_play__stats_ratings AS b
        ON b.account_id = w.account_id AND b.pull_id = w.data_pull_id AND b.object_name = w.object_name
),
app_projects AS (
    SELECT
        selector_value AS app_ref,
        CASE WHEN min(project_id) = max(project_id) THEN min(project_id) END AS project_id
    FROM core.project_bindings
    WHERE selector_type = 'store_app' AND source = 'google_play'
    GROUP BY selector_value
),
versioned AS (
    SELECT
        'google_play' AS source,
        l.account_id AS account_id,
        l.package_name AS store_app_ref,
        l.source_date AS source_date,
        l.source_tz AS source_tz,
        l.dimension AS dimension,
        CASE
            WHEN l.dimension = 'country' THEN l.country
            WHEN l.dimension IN ('device', 'device_name') THEN l.device
            WHEN l.dimension = 'carrier' THEN l.carrier
            WHEN l.dimension = 'language' THEN l.language
            WHEN l.dimension = 'os_version' THEN l.os_version
            WHEN l.dimension = 'app_version' THEN l.app_version
        END AS dimension_value,
        l.line_number AS line_number,
        nullif(TRY_CAST(l.daily_average_rating AS DECIMAL(38, 9)), 0) AS daily_average_rating,
        nullif(TRY_CAST(l.total_average_rating AS DECIMAL(38, 9)), 0) AS total_average_rating,
        p.project_id AS project_id,
        l.pulled_at AS pulled_at,
        l.pull_id AS pull_id,
        l.valid_from AS valid_from,
        l.valid_to AS valid_to
    FROM lines AS l
    LEFT JOIN app_projects AS p ON p.app_ref = l.package_name
),
keyed AS (
    -- per key (the core keys): is it still in core, and when did the last version that held it there end
    SELECT
        v.*,
        coalesce(bool_or(v.valid_to = CAST('infinity' AS TIMESTAMPTZ)) OVER (PARTITION BY
            v.source, v.account_id, v.store_app_ref, v.source_date, v.dimension, v.dimension_value, v.line_number
        ), false) AS key_current,
        max(v.valid_to) OVER (PARTITION BY
            v.source, v.account_id, v.store_app_ref, v.source_date, v.dimension, v.dimension_value, v.line_number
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
            k.source, k.account_id, k.store_app_ref, k.source_date, k.source_tz, k.dimension, k.dimension_value,
            k.line_number, k.daily_average_rating, k.total_average_rating, k.project_id
        ) END AS retracted_at
    FROM keyed AS k
)
SELECT
    r.source AS source,
    r.account_id AS account_id,
    r.store_app_ref AS store_app_ref,
    r.source_date AS source_date,
    r.source_tz AS source_tz,
    r.dimension AS dimension,
    r.dimension_value AS dimension_value,
    r.line_number AS line_number,
    r.daily_average_rating AS daily_average_rating,
    r.total_average_rating AS total_average_rating,
    r.project_id AS project_id,
    r.pulled_at AS pulled_at,
    r.pull_id AS pull_id,
    r.valid_from AS valid_from,
    r.valid_to AS valid_to,
    r.retracted_at AS retracted_at
FROM retracted AS r
-- stored by (valid_to, source_date) so zone maps skip superseded versions for a recent as_of (ADR-0026)
ORDER BY valid_to, source_date
