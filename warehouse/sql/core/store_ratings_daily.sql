-- SPDX-License-Identifier: AGPL-3.0-only
-- grain: one row per store app, source day, rating file breakdown, breakdown value and line
-- keys: source, account_id, store_app_ref, source_date, dimension, dimension_value, line_number
-- partition: source_date
-- The store's own average ratings (P14.20): Google Play's Daily Average Rating and Total Average Rating as
-- the report bucket's rating files ("stats/ratings/ratings_<package>_<YYYYMM>_<breakdown>.csv") state them,
-- one row per data line of the newest generation of each file (the stream's declared replacement rule,
-- applied by the shared builder of the raw __current views; pull_id and pulled_at name the winning pull).
-- Both values are Google's computations kept as DECIMAL(38,9), vendor_computed; MIA never averages ratings
-- (U-01). A cell that is not a number (older files write NA for a day without ratings) is NULL, and so is a 0
-- (newer files write 0 there; a star average lies in 1 to 5, ADR-0055). project_id comes from the store_app
-- binding of the package (U-09).
WITH lines AS (
    SELECT
        account_id,
        package_name,
        source_date,
        source_tz,
        dimension,
        line_number,
        nullif(json_extract_string(fields_json, '$."Country"'), '') AS country,
        nullif(json_extract_string(fields_json, '$."Device"'), '') AS device,
        nullif(json_extract_string(fields_json, '$."Carrier"'), '') AS carrier,
        nullif(json_extract_string(fields_json, '$."Language"'), '') AS language,
        nullif(json_extract_string(fields_json, '$."Android OS Version"'), '') AS os_version,
        nullif(json_extract_string(fields_json, '$."App Version Code"'), '') AS app_version,
        nullif(json_extract_string(fields_json, '$."Daily Average Rating"'), '') AS daily_average_rating,
        nullif(json_extract_string(fields_json, '$."Total Average Rating"'), '') AS total_average_rating,
        pulled_at,
        pull_id
    FROM raw.google_play__stats_ratings__current
),
app_projects AS (
    SELECT
        selector_value AS app_ref,
        CASE WHEN min(project_id) = max(project_id) THEN min(project_id) END AS project_id
    FROM core.project_bindings
    WHERE selector_type = 'store_app' AND source = 'google_play'
    GROUP BY selector_value
)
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
    l.pull_id AS pull_id
FROM lines AS l
LEFT JOIN app_projects AS p ON p.app_ref = l.package_name
