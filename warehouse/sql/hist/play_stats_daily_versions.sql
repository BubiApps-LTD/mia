-- SPDX-License-Identifier: AGPL-3.0-only
-- grain: one row per Google Play report file line (package, source day, family, breakdown, breakdown value and line), in every complete pull that held it
-- keys: source, account_id, store_app_ref, source_date, family, breakdown, breakdown_value, line_number, pull_id
-- partition: source_date
-- Every pull version of core.play_stats_daily (P14.20, V-02): the lines of every published object generation,
-- the replacement rule not applied. Per report file (object) a pull wins when it outranks every earlier pull
-- of that object in pulled_at order (the core precedence: newest generation, then pull time, then pull id):
-- valid_from is the pulled_at at which a version became the one core shows, valid_to the pulled_at of the
-- next winner ('infinity' while current; both NULL for a version that never won). The open versions are
-- core.play_stats_daily; retracted_at as in mia.lake.replacement.resolve. project_id is today's, as in core.
-- Values are cast as in core (Google's no-value 0 averages and Total User Installs are NULL, ADR-0055).
-- Nothing is computed (U-01).
WITH pulls AS (
    -- every published bucket pull of the statistics files; the object is the part of the revision before "@"
    SELECT
        account_id, stream, pull_id, data_pull_id, pulled_at, source_revision,
        regexp_extract(source_revision, '^(.*)@[0-9]+$', 1) AS object_name
    FROM raw.published_pulls
    WHERE source = 'google_play'
        AND stream IN ('stats_installs', 'stats_ratings', 'stats_crashes', 'stats_store_performance')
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
        account_id, stream, object_name, pull_id,
        pulled_at AS valid_from,
        coalesce(
            lead(pulled_at) OVER (PARTITION BY account_id, stream, object_name ORDER BY pulled_at, pull_id),
            CAST('infinity' AS TIMESTAMPTZ)
        ) AS valid_to
    FROM (
        SELECT
            *,
            max(precedence) OVER (
                PARTITION BY account_id, stream, object_name ORDER BY pulled_at, pull_id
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
        ON w.account_id = k.account_id AND w.stream = k.stream AND w.object_name = k.object_name
        AND w.pull_id = k.pull_id
),
raw_lines AS (
    SELECT 'stats_installs' AS file_stream, 'installs' AS family, * FROM raw.google_play__stats_installs
    UNION ALL BY NAME
    SELECT 'stats_ratings' AS file_stream, 'ratings' AS family, * FROM raw.google_play__stats_ratings
    UNION ALL BY NAME
    SELECT 'stats_crashes' AS file_stream, 'crashes' AS family, * FROM raw.google_play__stats_crashes
    UNION ALL BY NAME
    SELECT 'stats_store_performance' AS file_stream, 'store_performance' AS family, *
    FROM raw.google_play__stats_store_performance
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
        w.pulled_at,
        w.pull_id,
        w.valid_from,
        w.valid_to
    FROM replayed AS w
    JOIN raw_lines AS l
        ON l.account_id = w.account_id AND l.file_stream = w.stream AND l.pull_id = w.data_pull_id
        AND l.object_name = w.object_name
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
        pull_id,
        valid_from,
        valid_to
    FROM cells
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
        s.pull_id AS pull_id,
        s.valid_from AS valid_from,
        s.valid_to AS valid_to
    FROM stats AS s
    LEFT JOIN app_projects AS p ON p.app_ref = s.package_name
),
keyed AS (
    -- per key (the core keys): is it still in core, and when did the last version that held it there end
    SELECT
        v.*,
        coalesce(bool_or(v.valid_to = CAST('infinity' AS TIMESTAMPTZ)) OVER (PARTITION BY
            v.source, v.account_id, v.store_app_ref, v.source_date, v.family, v.breakdown, v.breakdown_value,
            v.line_number
        ), false) AS key_current,
        max(v.valid_to) OVER (PARTITION BY
            v.source, v.account_id, v.store_app_ref, v.source_date, v.family, v.breakdown, v.breakdown_value,
            v.line_number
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
            k.source, k.account_id, k.store_app_ref, k.source_date, k.source_tz, k.family, k.breakdown,
            k.breakdown_value, k.line_number, k.daily_user_installs, k.daily_user_uninstalls,
            k.daily_device_installs, k.daily_device_uninstalls, k.daily_device_upgrades, k.install_events,
            k.update_events, k.uninstall_events, k.active_device_installs, k.total_user_installs,
            k.daily_crashes, k.daily_anrs, k.daily_average_rating, k.total_average_rating,
            k.store_listing_visitors, k.store_listing_acquisitions, k.store_listing_conversion_rate,
            k.search_term, k.utm_source, k.utm_campaign, k.project_id
        ) END AS retracted_at
    FROM keyed AS k
)
SELECT
    r.source AS source,
    r.account_id AS account_id,
    r.store_app_ref AS store_app_ref,
    r.source_date AS source_date,
    r.source_tz AS source_tz,
    r.family AS family,
    r.breakdown AS breakdown,
    r.breakdown_value AS breakdown_value,
    r.line_number AS line_number,
    r.daily_user_installs AS daily_user_installs,
    r.daily_user_uninstalls AS daily_user_uninstalls,
    r.daily_device_installs AS daily_device_installs,
    r.daily_device_uninstalls AS daily_device_uninstalls,
    r.daily_device_upgrades AS daily_device_upgrades,
    r.install_events AS install_events,
    r.update_events AS update_events,
    r.uninstall_events AS uninstall_events,
    r.active_device_installs AS active_device_installs,
    r.total_user_installs AS total_user_installs,
    r.daily_crashes AS daily_crashes,
    r.daily_anrs AS daily_anrs,
    r.daily_average_rating AS daily_average_rating,
    r.total_average_rating AS total_average_rating,
    r.store_listing_visitors AS store_listing_visitors,
    r.store_listing_acquisitions AS store_listing_acquisitions,
    r.store_listing_conversion_rate AS store_listing_conversion_rate,
    r.search_term AS search_term,
    r.utm_source AS utm_source,
    r.utm_campaign AS utm_campaign,
    r.project_id AS project_id,
    r.pulled_at AS pulled_at,
    r.pull_id AS pull_id,
    r.valid_from AS valid_from,
    r.valid_to AS valid_to,
    r.retracted_at AS retracted_at
FROM retracted AS r
-- stored by (valid_to, source_date) so zone maps skip superseded versions for a recent as_of (ADR-0026)
ORDER BY valid_to, source_date
