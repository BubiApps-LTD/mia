-- SPDX-License-Identifier: AGPL-3.0-only
-- grain: one row per Google Play report file line (package, source day, family, breakdown, breakdown value and line)
-- keys: source, account_id, store_app_ref, source_date, family, breakdown, breakdown_value, line_number
-- partition: source_date
-- Google Play console statistics as the report bucket's files state them (C-05, P14.20): the installs,
-- ratings, crashes and store performance files ("stats/<family>/<family>_<package>_<YYYYMM>_<breakdown>.csv"),
-- one row per data line of the newest generation of each file (the stream's declared replacement rule,
-- applied by the shared builder of the raw __current views; pull_id and pulled_at name the winning pull).
-- Every value is Google's cell cast to its type and renamed; MIA computes nothing (U-01). Google's averages,
-- running totals and conversion rate are vendor_computed. A count cell may carry thousands separators
-- (removed before the cast); a cell that is not a number (Google writes NA for a day without ratings) is
-- NULL. Google's no-value 0 is NULL in exactly three columns (ADR-0055): the two star averages (a day without
-- ratings) and Total User Installs (a legacy column Google no longer fills); every other 0 is a real 0. Each breakdown restates the same app day split differently: never add breakdowns to each other.
-- project_id comes from the store_app binding of the package (U-09).
WITH lines AS (
    SELECT 'installs' AS family, * FROM raw.google_play__stats_installs__current
    UNION ALL BY NAME
    SELECT 'ratings' AS family, * FROM raw.google_play__stats_ratings__current
    UNION ALL BY NAME
    SELECT 'crashes' AS family, * FROM raw.google_play__stats_crashes__current
    UNION ALL BY NAME
    SELECT 'store_performance' AS family, * FROM raw.google_play__stats_store_performance__current
),
cells AS (
    SELECT
        l.account_id,
        l.package_name,
        l.source_date,
        l.source_tz,
        l.family,
        l.dimension,
        l.line_number,
        nullif(json_extract_string(l.fields_json, '$."Country"'), '') AS country,
        nullif(json_extract_string(l.fields_json, '$."Country/Region"'), '') AS country_region,
        nullif(json_extract_string(l.fields_json, '$."Country / region"'), '') AS country_region_spaced,
        nullif(json_extract_string(l.fields_json, '$."Traffic source"'), '') AS traffic_source,
        nullif(json_extract_string(l.fields_json, '$."Device"'), '') AS device,
        nullif(json_extract_string(l.fields_json, '$."Carrier"'), '') AS carrier,
        nullif(json_extract_string(l.fields_json, '$."Language"'), '') AS language,
        nullif(json_extract_string(l.fields_json, '$."Android OS Version"'), '') AS os_version,
        nullif(json_extract_string(l.fields_json, '$."App Version Code"'), '') AS app_version,
        nullif(json_extract_string(l.fields_json, '$."Daily User Installs"'), '') AS daily_user_installs,
        nullif(json_extract_string(l.fields_json, '$."Daily User Uninstalls"'), '') AS daily_user_uninstalls,
        nullif(json_extract_string(l.fields_json, '$."Daily Device Installs"'), '') AS daily_device_installs,
        nullif(json_extract_string(l.fields_json, '$."Daily Device Uninstalls"'), '') AS daily_device_uninstalls,
        nullif(json_extract_string(l.fields_json, '$."Daily Device Upgrades"'), '') AS daily_device_upgrades,
        nullif(json_extract_string(l.fields_json, '$."Install events"'), '') AS install_events,
        nullif(json_extract_string(l.fields_json, '$."Update events"'), '') AS update_events,
        nullif(json_extract_string(l.fields_json, '$."Uninstall events"'), '') AS uninstall_events,
        nullif(json_extract_string(l.fields_json, '$."Active Device Installs"'), '') AS active_device_installs,
        nullif(json_extract_string(l.fields_json, '$."Total User Installs"'), '') AS total_user_installs,
        nullif(json_extract_string(l.fields_json, '$."Daily Crashes"'), '') AS daily_crashes,
        nullif(json_extract_string(l.fields_json, '$."Daily ANRs"'), '') AS daily_anrs,
        nullif(json_extract_string(l.fields_json, '$."Daily Average Rating"'), '') AS daily_average_rating,
        nullif(json_extract_string(l.fields_json, '$."Total Average Rating"'), '') AS total_average_rating,
        nullif(json_extract_string(l.fields_json, '$."Store listing visitors"'), '') AS store_listing_visitors,
        nullif(json_extract_string(l.fields_json, '$."Store listing acquisitions"'), '')
            AS store_listing_acquisitions,
        nullif(json_extract_string(l.fields_json, '$."Store listing conversion rate"'), '')
            AS store_listing_conversion_rate,
        nullif(json_extract_string(l.fields_json, '$."Search term"'), '') AS search_term,
        nullif(json_extract_string(l.fields_json, '$."UTM source"'), '') AS utm_source,
        nullif(json_extract_string(l.fields_json, '$."UTM campaign"'), '') AS utm_campaign,
        l.pulled_at,
        l.pull_id
    FROM lines AS l
),
stats AS (
    SELECT
        account_id,
        package_name,
        source_date,
        source_tz,
        family,
        dimension AS breakdown,
        CASE
            WHEN dimension = 'country' THEN coalesce(country, country_region, country_region_spaced)
            WHEN dimension = 'traffic_source' THEN traffic_source
            WHEN dimension IN ('device', 'device_name') THEN device
            WHEN dimension = 'carrier' THEN carrier
            WHEN dimension = 'language' THEN language
            WHEN dimension = 'os_version' THEN os_version
            WHEN dimension = 'app_version' THEN app_version
        END AS breakdown_value,
        line_number,
        TRY_CAST(replace(daily_user_installs, ',', '') AS BIGINT) AS daily_user_installs,
        TRY_CAST(replace(daily_user_uninstalls, ',', '') AS BIGINT) AS daily_user_uninstalls,
        TRY_CAST(replace(daily_device_installs, ',', '') AS BIGINT) AS daily_device_installs,
        TRY_CAST(replace(daily_device_uninstalls, ',', '') AS BIGINT) AS daily_device_uninstalls,
        TRY_CAST(replace(daily_device_upgrades, ',', '') AS BIGINT) AS daily_device_upgrades,
        TRY_CAST(replace(install_events, ',', '') AS BIGINT) AS install_events,
        TRY_CAST(replace(update_events, ',', '') AS BIGINT) AS update_events,
        TRY_CAST(replace(uninstall_events, ',', '') AS BIGINT) AS uninstall_events,
        TRY_CAST(replace(active_device_installs, ',', '') AS BIGINT) AS active_device_installs,
        nullif(TRY_CAST(replace(total_user_installs, ',', '') AS BIGINT), 0) AS total_user_installs,
        TRY_CAST(replace(daily_crashes, ',', '') AS BIGINT) AS daily_crashes,
        TRY_CAST(replace(daily_anrs, ',', '') AS BIGINT) AS daily_anrs,
        nullif(TRY_CAST(daily_average_rating AS DECIMAL(38, 9)), 0) AS daily_average_rating,
        nullif(TRY_CAST(total_average_rating AS DECIMAL(38, 9)), 0) AS total_average_rating,
        TRY_CAST(replace(store_listing_visitors, ',', '') AS BIGINT) AS store_listing_visitors,
        TRY_CAST(replace(store_listing_acquisitions, ',', '') AS BIGINT) AS store_listing_acquisitions,
        store_listing_conversion_rate,
        search_term,
        utm_source,
        utm_campaign,
        pulled_at,
        pull_id
    FROM cells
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
    s.account_id AS account_id,
    s.package_name AS store_app_ref,
    s.source_date AS source_date,
    s.source_tz AS source_tz,
    s.family AS family,
    s.breakdown AS breakdown,
    s.breakdown_value AS breakdown_value,
    s.line_number AS line_number,
    s.daily_user_installs AS daily_user_installs,
    s.daily_user_uninstalls AS daily_user_uninstalls,
    s.daily_device_installs AS daily_device_installs,
    s.daily_device_uninstalls AS daily_device_uninstalls,
    s.daily_device_upgrades AS daily_device_upgrades,
    s.install_events AS install_events,
    s.update_events AS update_events,
    s.uninstall_events AS uninstall_events,
    s.active_device_installs AS active_device_installs,
    s.total_user_installs AS total_user_installs,
    s.daily_crashes AS daily_crashes,
    s.daily_anrs AS daily_anrs,
    s.daily_average_rating AS daily_average_rating,
    s.total_average_rating AS total_average_rating,
    s.store_listing_visitors AS store_listing_visitors,
    s.store_listing_acquisitions AS store_listing_acquisitions,
    s.store_listing_conversion_rate AS store_listing_conversion_rate,
    s.search_term AS search_term,
    s.utm_source AS utm_source,
    s.utm_campaign AS utm_campaign,
    p.project_id AS project_id,
    s.pulled_at AS pulled_at,
    s.pull_id AS pull_id
FROM stats AS s
LEFT JOIN app_projects AS p ON p.app_ref = s.package_name
